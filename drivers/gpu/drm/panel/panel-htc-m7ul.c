// SPDX-License-Identifier: GPL-2.0-only

#include <linux/clk.h>
#include <linux/delay.h>
#include <linux/gpio/consumer.h>
#include <linux/i2c.h>
#include <linux/mod_devicetable.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/regulator/consumer.h>
#include <linux/slab.h>

#include <drm/drm_mipi_dsi.h>
#include <drm/drm_modes.h>
#include <drm/drm_panel.h>
#include <drm/drm_probe_helper.h>

#include <video/mipi_display.h>

/* HTC's backlight PWM IC answers at 7-bit 0x36 on the GSBI2 bus. */
#define M7UL_PWM_I2C_ADDRESS	0x36
#define M7UL_PWM_REVISION_REG	0x1f

struct m7ul_panel {
	struct drm_panel panel;
	struct mipi_dsi_device *dsi;
	struct regulator_bulk_data supplies[2];
	struct gpio_desc *reset_gpio;
	struct gpio_desc *vdd5v_en_gpio;
	struct gpio_desc *vddn5v_en_gpio;
	struct gpio_desc *backlight_gpio;
	struct clk *xo_clk;
	struct i2c_adapter *pwm_adapter;
	struct i2c_client *pwm_client;
};

static struct mipi_dsi_device *m7ul_dbg_dsi;

/* Diagnostic: poke the panel over the software DSI DMA path. */
static void m7ul_dbg_fill(struct mipi_dsi_device *dsi, int mode)
{
	const int w = 1080, h = 1920, wc = w * 3;
	u8 *buf = kmalloc(wc + 1, GFP_KERNEL);
	int y, x, ret;

	if (!buf)
		return;
	ret = mipi_dsi_dcs_set_column_address(dsi, 0, w - 1);
	ret |= mipi_dsi_dcs_set_page_address(dsi, 0, h - 1);
	pr_emerg("M7_DCS_FILL addr ret=%d\n", ret);
	for (y = 0; y < h; y++) {
		u8 r = 0xff, g = 0xff, b = 0xff;

		if (mode == 5) {
			r = y < h / 3 ? 0xff : 0;
			g = y >= h / 3 && y < 2 * h / 3 ? 0xff : 0;
			b = y >= 2 * h / 3 ? 0xff : 0;
		}
		buf[0] = y ? MIPI_DCS_WRITE_MEMORY_CONTINUE : MIPI_DCS_WRITE_MEMORY_START;
		for (x = 0; x < w; x++) {
			buf[1 + x * 3] = r;
			buf[2 + x * 3] = g;
			buf[3 + x * 3] = b;
		}
		ret = mipi_dsi_dcs_write_buffer(dsi, buf, wc + 1);
		if (ret < 0) {
			pr_emerg("M7_DCS_FILL line %d ret=%d\n", y, ret);
			break;
		}
	}
	pr_emerg("M7_DCS_FILL done y=%d\n", y);
	kfree(buf);
}

static int m7ul_dbg_set(const char *val, const struct kernel_param *kp)
{
	struct mipi_dsi_device *dsi = m7ul_dbg_dsi;
	u8 pm = 0, pf = 0;
	int cmd, ret;

	if (!dsi || kstrtoint(val, 0, &cmd))
		return -EINVAL;
	switch (cmd) {
	case 1:
		ret = mipi_dsi_dcs_get_power_mode(dsi, &pm);
		pr_emerg("M7_DCS power_mode ret=%d %02x\n", ret, pm);
		ret = mipi_dsi_dcs_get_pixel_format(dsi, &pf);
		pr_emerg("M7_DCS pixel_format ret=%d %02x\n", ret, pf);
		break;
	case 2:
		ret = mipi_dsi_dcs_write(dsi, 0x23, NULL, 0);
		pr_emerg("M7_DCS all_pixels_on ret=%d\n", ret);
		break;
	case 3:
		ret = mipi_dsi_dcs_write(dsi, 0x13, NULL, 0);
		pr_emerg("M7_DCS normal_mode ret=%d\n", ret);
		break;
	case 4:
		ret = mipi_dsi_dcs_write(dsi, 0x22, NULL, 0);
		pr_emerg("M7_DCS all_pixels_off ret=%d\n", ret);
		break;
	case 5:
	case 6:
		m7ul_dbg_fill(dsi, cmd);
		break;
	case 7:
		ret = mipi_dsi_dcs_set_tear_on(dsi, MIPI_DSI_DCS_TEAR_MODE_VBLANK);
		pr_emerg("M7_DCS tear_on ret=%d\n", ret);
		break;
	default:
		return -EINVAL;
	}
	return 0;
}

static const struct kernel_param_ops m7ul_dbg_ops = { .set = m7ul_dbg_set };
module_param_cb(m7_dcs, &m7ul_dbg_ops, NULL, 0200);

static inline struct m7ul_panel *to_m7ul_panel(struct drm_panel *panel)
{
	return container_of(panel, struct m7ul_panel, panel);
}

static void m7ul_put_pwm_adapter(void *data)
{
	i2c_put_adapter(data);
}

struct m7ul_pwm_write {
	u8 reg;
	u8 val;
};

/* HTC's resume sequence for PWM IC revision >= 2 (mipi_m7.c idx/val). */
static const struct m7ul_pwm_write m7ul_pwm_rev2_init[] = {
	{ 0x50, 0x02 }, { 0x01, 0x09 }, { 0x02, 0x78 }, { 0x05, 0x14 },
	{ 0x00, 0x04 },
};

/* ... and for older revisions (idx1/val1 at full brightness); untested. */
static const struct m7ul_pwm_write m7ul_pwm_rev1_init[] = {
	{ 0x00, 0x04 }, { 0x01, 0x09 }, { 0x02, 0x78 }, { 0x03, 0xff },
	{ 0x05, 0x14 },
};

static int m7ul_pwm_write_seq(struct m7ul_panel *ctx,
			      const struct m7ul_pwm_write *seq, int count)
{
	int i, ret;

	for (i = 0; i < count; i++) {
		ret = i2c_smbus_write_byte_data(ctx->pwm_client, seq[i].reg,
						seq[i].val);
		if (ret)
			return ret;
	}
	return 0;
}

/*
 * The PWM IC only answers while BL_HW_EN is high (its revision read fails
 * with -ENXIO before), so enable the pin first. Brightness is fixed at the
 * vendor's maximum until a backlight device is registered.
 */
static void m7ul_backlight_on(struct m7ul_panel *ctx)
{
	struct device *dev = &ctx->dsi->dev;
	s32 revision;
	int ret;

	if (!ctx->pwm_client)
		return;

	pr_emerg("M7_PANEL_BACKLIGHT_BEGIN\n");
	gpiod_set_value_cansleep(ctx->backlight_gpio, 1);
	usleep_range(4000, 5000);

	revision = i2c_smbus_read_byte_data(ctx->pwm_client,
					    M7UL_PWM_REVISION_REG);
	if (revision < 0) {
		pr_emerg("M7_PANEL_PWM_REVISION_FAIL %d\n", (int)revision);
		dev_err(dev, "failed to read backlight PWM revision: %d\n",
			(int)revision);
		gpiod_set_value_cansleep(ctx->backlight_gpio, 0);
		return;
	}
	pr_emerg("M7_PANEL_PWM_REVISION %d\n", (int)revision);
	dev_info(dev, "backlight PWM revision %d\n", (int)revision);

	if (revision >= 2) {
		ret = m7ul_pwm_write_seq(ctx, m7ul_pwm_rev2_init,
					 ARRAY_SIZE(m7ul_pwm_rev2_init));
		if (!ret) {
			msleep(12);
			ret = i2c_smbus_write_byte_data(ctx->pwm_client, 0x03, 0xff);
		}
	} else {
		ret = m7ul_pwm_write_seq(ctx, m7ul_pwm_rev1_init,
					 ARRAY_SIZE(m7ul_pwm_rev1_init));
	}
	if (ret) {
		pr_emerg("M7_PANEL_BACKLIGHT_FAIL %d\n", ret);
		dev_err(dev, "failed to program backlight PWM: %d\n", ret);
		gpiod_set_value_cansleep(ctx->backlight_gpio, 0);
		return;
	}
	pr_emerg("M7_PANEL_BACKLIGHT_DONE\n");
}

static void m7ul_panel_power_off(struct m7ul_panel *ctx)
{
	gpiod_set_value_cansleep(ctx->backlight_gpio, 0);
	gpiod_set_value_cansleep(ctx->reset_gpio, 1);
	usleep_range(3000, 4000);
	gpiod_set_value_cansleep(ctx->vddn5v_en_gpio, 0);
	usleep_range(2000, 3000);
	gpiod_set_value_cansleep(ctx->vdd5v_en_gpio, 0);
	usleep_range(8000, 10000);
}

static int m7ul_panel_prepare(struct drm_panel *panel)
{
	struct m7ul_panel *ctx = to_m7ul_panel(panel);
	struct device *dev = &ctx->dsi->dev;
	int ret;

	/* The active-low descriptor maps logical 1 to an asserted reset. */
	pr_emerg("M7_PANEL_PREPARE_BEGIN\n");
	gpiod_set_value_cansleep(ctx->reset_gpio, 1);
	gpiod_set_value_cansleep(ctx->backlight_gpio, 0);

	/* HTC enables the I/O rail before the analog supply. */
	pr_emerg("M7_PANEL_VDDIO_BEGIN\n");
	ret = regulator_enable(ctx->supplies[0].consumer);
	if (ret) {
		pr_emerg("M7_PANEL_VDDIO_FAIL %d\n", ret);
		return dev_err_probe(dev, ret, "failed to enable panel VDDIO\n");
	}
	pr_emerg("M7_PANEL_VDDIO_DONE\n");

	pr_emerg("M7_PANEL_VDD_BEGIN\n");
	ret = regulator_enable(ctx->supplies[1].consumer);
	if (ret) {
		pr_emerg("M7_PANEL_VDD_FAIL %d\n", ret);
		regulator_disable(ctx->supplies[0].consumer);
		return dev_err_probe(dev, ret, "failed to enable panel VDD\n");
	}
	pr_emerg("M7_PANEL_VDD_DONE\n");

	usleep_range(1000, 2000);
	pr_emerg("M7_PANEL_BOOST_POS_BEGIN\n");
	gpiod_set_value_cansleep(ctx->vdd5v_en_gpio, 1);
	usleep_range(2000, 3000);
	pr_emerg("M7_PANEL_BOOST_NEG_BEGIN\n");
	gpiod_set_value_cansleep(ctx->vddn5v_en_gpio, 1);
	usleep_range(7000, 8000);
	pr_emerg("M7_PANEL_RESET_RELEASE\n");
	gpiod_set_value_cansleep(ctx->reset_gpio, 0);

	/* HTC's panel sequence pulses XO_D0 after releasing reset. */
	pr_emerg("M7_PANEL_XO_BEGIN\n");
	ret = clk_prepare_enable(ctx->xo_clk);
	if (ret) {
		pr_emerg("M7_PANEL_XO_FAIL %d\n", ret);
		goto power_off;
	}

	usleep_range(10000, 11000);
	clk_disable_unprepare(ctx->xo_clk);
	pr_emerg("M7_PANEL_PREPARE_DONE\n");

	return 0;

power_off:
	m7ul_panel_power_off(ctx);
	regulator_bulk_disable(ARRAY_SIZE(ctx->supplies), ctx->supplies);
	return dev_err_probe(dev, ret, "failed to pulse panel XO clock\n");
}

static int m7ul_panel_unprepare(struct drm_panel *panel)
{
	struct m7ul_panel *ctx = to_m7ul_panel(panel);
	int ret;

	m7ul_panel_power_off(ctx);

	ret = regulator_bulk_disable(ARRAY_SIZE(ctx->supplies), ctx->supplies);
	if (ret)
		return dev_err_probe(&ctx->dsi->dev, ret,
				     "failed to disable panel supplies\n");

	return 0;
}

static int m7ul_panel_enable(struct drm_panel *panel)
{
	struct m7ul_panel *ctx = to_m7ul_panel(panel);
	struct mipi_dsi_multi_context dsi_ctx = { .dsi = ctx->dsi };

	pr_emerg("M7_PANEL_ENABLE_BEGIN\n");
	mipi_dsi_dcs_exit_sleep_mode_multi(&dsi_ctx);
	mipi_dsi_msleep(&dsi_ctx, 120);

	/*
	 * The panel has no valid write window after reset: pixels from the MDP
	 * command-mode stream (write_memory_start/continue) are dropped until
	 * the window is set, while the panel still answers every other command.
	 */
	mipi_dsi_dcs_set_column_address_multi(&dsi_ctx, 0, 1080 - 1);
	mipi_dsi_dcs_set_page_address_multi(&dsi_ctx, 0, 1920 - 1);

	/* HTC's minimal panel path still enables the DCS brightness block. */
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, MIPI_DCS_WRITE_CONTROL_DISPLAY, 0x2c);
	mipi_dsi_dcs_set_display_brightness_multi(&dsi_ctx, 0xff);
	mipi_dsi_dcs_set_display_on_multi(&dsi_ctx);
	if (dsi_ctx.accum_err) {
		pr_emerg("M7_PANEL_ENABLE_FAIL %d\n", dsi_ctx.accum_err);
		return dsi_ctx.accum_err;
	}
	pr_emerg("M7_PANEL_ENABLE_DONE\n");

	m7ul_backlight_on(ctx);
	return 0;
}

static int m7ul_panel_disable(struct drm_panel *panel)
{
	struct m7ul_panel *ctx = to_m7ul_panel(panel);
	struct mipi_dsi_multi_context dsi_ctx = { .dsi = ctx->dsi };

	gpiod_set_value_cansleep(ctx->backlight_gpio, 0);
	mipi_dsi_dcs_set_display_off_multi(&dsi_ctx);
	mipi_dsi_msleep(&dsi_ctx, 20);
	mipi_dsi_dcs_enter_sleep_mode_multi(&dsi_ctx);
	mipi_dsi_msleep(&dsi_ctx, 120);

	return dsi_ctx.accum_err;
}

static const struct drm_display_mode m7ul_panel_mode = {
	.clock = (1080 + 27 + 10 + 38) * (1920 + 4 + 2 + 4) * 60 / 1000,
	.hdisplay = 1080,
	.hsync_start = 1080 + 27,
	.hsync_end = 1080 + 27 + 10,
	.htotal = 1080 + 27 + 10 + 38,
	.vdisplay = 1920,
	.vsync_start = 1920 + 4,
	.vsync_end = 1920 + 4 + 2,
	.vtotal = 1920 + 4 + 2 + 4,
	.width_mm = 58,
	.height_mm = 103,
	.type = DRM_MODE_TYPE_DRIVER | DRM_MODE_TYPE_PREFERRED,
};

static int m7ul_panel_get_modes(struct drm_panel *panel,
				struct drm_connector *connector)
{
	struct drm_display_mode *mode;

	mode = drm_mode_duplicate(connector->dev, &m7ul_panel_mode);
	if (!mode)
		return -ENOMEM;

	drm_mode_set_name(mode);
	connector->display_info.width_mm = mode->width_mm;
	connector->display_info.height_mm = mode->height_mm;
	drm_mode_probed_add(connector, mode);

	return 1;
}

static const struct drm_panel_funcs m7ul_panel_funcs = {
	.prepare = m7ul_panel_prepare,
	.unprepare = m7ul_panel_unprepare,
	.enable = m7ul_panel_enable,
	.disable = m7ul_panel_disable,
	.get_modes = m7ul_panel_get_modes,
};

static int m7ul_panel_probe(struct mipi_dsi_device *dsi)
{
	struct device *dev = &dsi->dev;
	struct m7ul_panel *ctx;
	struct device_node *bus_np;
	int ret;

	ctx = devm_drm_panel_alloc(dev, struct m7ul_panel, panel,
				   &m7ul_panel_funcs, DRM_MODE_CONNECTOR_DSI);
	if (IS_ERR(ctx))
		return PTR_ERR(ctx);

	ctx->supplies[0].supply = "vddio";
	ctx->supplies[1].supply = "vdd";
	ret = devm_regulator_bulk_get(dev, ARRAY_SIZE(ctx->supplies),
				      ctx->supplies);
	if (ret)
		return dev_err_probe(dev, ret, "failed to get panel supplies\n");

	ctx->reset_gpio = devm_gpiod_get(dev, "reset", GPIOD_OUT_HIGH);
	if (IS_ERR(ctx->reset_gpio))
		return dev_err_probe(dev, PTR_ERR(ctx->reset_gpio),
				     "failed to get reset GPIO\n");

	ctx->vdd5v_en_gpio = devm_gpiod_get(dev, "vdd5v-en", GPIOD_OUT_LOW);
	if (IS_ERR(ctx->vdd5v_en_gpio))
		return dev_err_probe(dev, PTR_ERR(ctx->vdd5v_en_gpio),
				     "failed to get positive boost GPIO\n");

	ctx->vddn5v_en_gpio = devm_gpiod_get(dev, "vddn5v-en", GPIOD_OUT_LOW);
	if (IS_ERR(ctx->vddn5v_en_gpio))
		return dev_err_probe(dev, PTR_ERR(ctx->vddn5v_en_gpio),
				     "failed to get negative boost GPIO\n");

	ctx->backlight_gpio = devm_gpiod_get(dev, "backlight", GPIOD_OUT_LOW);
	if (IS_ERR(ctx->backlight_gpio))
		return dev_err_probe(dev, PTR_ERR(ctx->backlight_gpio),
				     "failed to get backlight GPIO\n");

	ctx->xo_clk = devm_clk_get(dev, "xo");
	if (IS_ERR(ctx->xo_clk))
		return dev_err_probe(dev, PTR_ERR(ctx->xo_clk),
				     "failed to get XO clock\n");

	/*
	 * The backlight PWM IC sits on a separate I2C bus. Resolve the bus
	 * phandle so the panel driver can read the revision without
	 * registering a backlight consumer. A missing bus is not fatal:
	 * the panel still drives the display, only the backlight stays off.
	 */
	bus_np = of_parse_phandle(dev->of_node, "pwm-i2c-bus", 0);
	if (!bus_np) {
		dev_warn(dev, "no backlight PWM bus phandle\n");
	} else {
		ctx->pwm_adapter = of_get_i2c_adapter_by_node(bus_np);
		of_node_put(bus_np);
		if (!ctx->pwm_adapter) {
			dev_warn(dev, "backlight PWM bus not ready\n");
		} else {
			ret = devm_add_action_or_reset(dev, m7ul_put_pwm_adapter,
						       ctx->pwm_adapter);
			if (ret)
				return ret;
			ctx->pwm_client = devm_i2c_new_dummy_device(dev,
								    ctx->pwm_adapter,
								    M7UL_PWM_I2C_ADDRESS);
			if (IS_ERR(ctx->pwm_client)) {
				ret = PTR_ERR(ctx->pwm_client);
				dev_warn(dev, "no backlight PWM device: %d\n", ret);
				ctx->pwm_client = NULL;
			}
		}
	}
	ctx->dsi = dsi;
	m7ul_dbg_dsi = dsi;
	mipi_dsi_set_drvdata(dsi, ctx);

	dsi->lanes = 4;
	dsi->format = MIPI_DSI_FMT_RGB888;
	dsi->mode_flags = MIPI_DSI_MODE_LPM | MIPI_DSI_CLOCK_NON_CONTINUOUS;
	ctx->panel.prepare_prev_first = true;

	drm_panel_add(&ctx->panel);

	ret = devm_mipi_dsi_attach(dev, dsi);
	if (ret) {
		drm_panel_remove(&ctx->panel);
		return dev_err_probe(dev, ret, "failed to attach to DSI host\n");
	}

	return 0;
}

static void m7ul_panel_remove(struct mipi_dsi_device *dsi)
{
	struct m7ul_panel *ctx = mipi_dsi_get_drvdata(dsi);

	drm_panel_remove(&ctx->panel);
}

static const struct of_device_id m7ul_panel_of_match[] = {
	{ .compatible = "htc,m7ul-panel" },
	{ /* sentinel */ }
};
MODULE_DEVICE_TABLE(of, m7ul_panel_of_match);

static struct mipi_dsi_driver m7ul_panel_driver = {
	.probe = m7ul_panel_probe,
	.remove = m7ul_panel_remove,
	.driver = {
		.name = "panel-htc-m7ul",
		.of_match_table = m7ul_panel_of_match,
	},
};
module_mipi_dsi_driver(m7ul_panel_driver);

MODULE_DESCRIPTION("HTC One M7 UL JDI/Samsung DSI panel driver");
MODULE_LICENSE("GPL");

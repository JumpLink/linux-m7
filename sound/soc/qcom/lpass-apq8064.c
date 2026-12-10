// SPDX-License-Identifier: GPL-2.0-only
/*
 * lpass-apq8064.c -- ALSA SoC CPU DAI driver for the APQ8064 LPASS MI2S port
 *
 * The LPAIF block of APQ8064 is the one IPQ806x inherited, but its I2S
 * control registers start at 0x0004 and are ordered codec speaker, codec
 * mic, MI2S, secondary speaker, secondary mic (the reset values read back as
 * five identical I2S_CTL words at 0x04..0x14, followed by DMIC_CTL and the
 * four DMIC volume registers). Only the MI2S port is exposed, as DAI
 * MI2S_PRIMARY, so its control word at 0x000c is the single I2S port here.
 * The DMA and interrupt blocks match IPQ806x.
 *
 * Without the ADSP the application processor drives the MI2S port itself,
 * which is enough for amplifiers that need no codec on the SLIMbus side.
 *
 * The LCC rate-gates the MI2S OSR source, and lpass-cpu enables the OSR
 * clock before hw_params, so the OSR keeps the rate the devicetree assigns
 * (12.288 MHz). The bit clock divider (1..16) reaches 32, 48 and 96 kHz
 * from there at 16 and 32 bits per slot, but not 24 bits or lower rates.
 */

#include <linux/device.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <sound/pcm.h>
#include <sound/soc.h>

#include <dt-bindings/sound/qcom,lpass.h>

#include "lpass-lpaif-reg.h"
#include "lpass.h"

/* DMACTL AUDIO_INTF: 1 codec, 2 PCM, 3 secondary I2S, 4 MI2S */
#define APQ8064_LPAIF_AUDINTF_MI2S	4

enum apq8064_lpaif_dma_channels {
	APQ8064_LPAIF_RDMA_CHAN_MI2S,
};

static struct snd_soc_dai_driver apq8064_lpass_cpu_dai_driver = {
	.id	= MI2S_PRIMARY,
	.playback = {
		.stream_name	= "lpass-cpu-playback",
		.formats	= SNDRV_PCM_FMTBIT_S16 |
					SNDRV_PCM_FMTBIT_S32,
		.rates		= SNDRV_PCM_RATE_32000 |
					SNDRV_PCM_RATE_48000 |
					SNDRV_PCM_RATE_96000,
		.rate_min	= 32000,
		.rate_max	= 96000,
		.channels_min	= 1,
		.channels_max	= 8,
	},
	.ops    = &asoc_qcom_lpass_cpu_dai_ops,
};

static int apq8064_lpass_alloc_dma_channel(struct lpass_data *drvdata, int dir,
					   unsigned int dai_id)
{
	if (dir == SNDRV_PCM_STREAM_PLAYBACK)
		return APQ8064_LPAIF_RDMA_CHAN_MI2S;
	else	/* Capture currently not implemented */
		return -EINVAL;
}

static int apq8064_lpass_free_dma_channel(struct lpass_data *drvdata, int chan,
					  unsigned int dai_id)
{
	return 0;
}

static const struct lpass_variant apq8064_data = {
	.i2sctrl_reg_base	= 0x000c,
	.i2sctrl_reg_stride	= 0x04,
	.i2s_ports		= 1,
	.irq_reg_base		= 0x3000,
	.irq_reg_stride		= 0x1000,
	.irq_ports		= 3,
	.rdma_reg_base		= 0x6000,
	.rdma_reg_stride	= 0x1000,
	.rdma_channels		= 4,
	.wrdma_reg_base		= 0xB000,
	.wrdma_reg_stride	= 0x1000,
	.wrdma_channel_start	= 5,
	.wrdma_channels		= 4,
	.dmactl_audif_start	= APQ8064_LPAIF_AUDINTF_MI2S - MI2S_PRIMARY,
	.loopback		= REG_FIELD_ID(0x000c, 15, 15, 1, 0x4),
	.spken			= REG_FIELD_ID(0x000c, 14, 14, 1, 0x4),
	.spkmode		= REG_FIELD_ID(0x000c, 10, 13, 1, 0x4),
	.spkmono		= REG_FIELD_ID(0x000c, 9, 9, 1, 0x4),
	.micen			= REG_FIELD_ID(0x000c, 8, 8, 1, 0x4),
	.micmode		= REG_FIELD_ID(0x000c, 4, 7, 1, 0x4),
	.micmono		= REG_FIELD_ID(0x000c, 3, 3, 1, 0x4),
	.wssrc			= REG_FIELD_ID(0x000c, 2, 2, 1, 0x4),
	.bitwidth		= REG_FIELD_ID(0x000c, 0, 1, 1, 0x4),

	.rdma_dyncclk		= REG_FIELD_ID(0x6000, 12, 12, 4, 0x1000),
	.rdma_bursten		= REG_FIELD_ID(0x6000, 11, 11, 4, 0x1000),
	.rdma_wpscnt		= REG_FIELD_ID(0x6000, 8, 10, 4, 0x1000),
	.rdma_intf		= REG_FIELD_ID(0x6000, 4, 7, 4, 0x1000),
	.rdma_fifowm		= REG_FIELD_ID(0x6000, 1, 3, 4, 0x1000),
	.rdma_enable		= REG_FIELD_ID(0x6000, 0, 0, 4, 0x1000),

	.wrdma_dyncclk		= REG_FIELD_ID(0xB000, 12, 12, 4, 0x1000),
	.wrdma_bursten		= REG_FIELD_ID(0xB000, 11, 11, 4, 0x1000),
	.wrdma_wpscnt		= REG_FIELD_ID(0xB000, 8, 10, 4, 0x1000),
	.wrdma_intf		= REG_FIELD_ID(0xB000, 4, 7, 4, 0x1000),
	.wrdma_fifowm		= REG_FIELD_ID(0xB000, 1, 3, 4, 0x1000),
	.wrdma_enable		= REG_FIELD_ID(0xB000, 0, 0, 4, 0x1000),

	.dai_driver		= &apq8064_lpass_cpu_dai_driver,
	.num_dai		= 1,
	.dai_osr_clk_names	= (const char *[]) {
				"mi2s-osr-clk",
				},
	.dai_bit_clk_names	= (const char *[]) {
				"mi2s-bit-clk",
				},
	.alloc_dma_channel	= apq8064_lpass_alloc_dma_channel,
	.free_dma_channel	= apq8064_lpass_free_dma_channel,
};

static const struct of_device_id apq8064_lpass_cpu_device_id[] = {
	{ .compatible = "qcom,apq8064-lpass-cpu", .data = &apq8064_data },
	{}
};
MODULE_DEVICE_TABLE(of, apq8064_lpass_cpu_device_id);

static struct platform_driver apq8064_lpass_cpu_platform_driver = {
	.driver	= {
		.name		= "apq8064-lpass-cpu",
		.of_match_table	= apq8064_lpass_cpu_device_id,
	},
	.probe	= asoc_qcom_lpass_cpu_platform_probe,
	.remove = asoc_qcom_lpass_cpu_platform_remove,
};
module_platform_driver(apq8064_lpass_cpu_platform_driver);

MODULE_DESCRIPTION("APQ8064 LPASS CPU Driver");
MODULE_LICENSE("GPL");

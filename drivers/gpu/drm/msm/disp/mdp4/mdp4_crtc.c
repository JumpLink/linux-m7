// SPDX-License-Identifier: GPL-2.0-only
/*
 * Copyright (C) 2013 Red Hat
 * Author: Rob Clark <robdclark@gmail.com>
 */

#include <linux/delay.h>
#include <linux/dma-mapping.h>
#include <linux/gfp.h>
#include <linux/iommu.h>
#include <linux/of.h>
#include <linux/of_address.h>

#include <drm/drm_crtc.h>
#include <drm/drm_flip_work.h>
#include <drm/drm_managed.h>
#include <drm/drm_mode.h>
#include <drm/drm_probe_helper.h>
#include <drm/drm_vblank.h>

#include "mdp4_kms.h"
#include "msm_gem.h"

struct mdp4_crtc {
	struct drm_crtc base;
	char name[8];
	int ovlp;
	enum mdp4_dma dma;
	bool cmd_mode;

	/*
	 * Command-mode panels have no scanout clock, so DMA_P_DONE (the vblank)
	 * only follows a kick. While somebody waits for a vblank, refresh_work
	 * pushes a frame after each completed one.
	 */
	struct delayed_work refresh_work;
	bool vblank_wanted;
	/* The encoder streams to the DSI host: only then may a frame be kicked. */
	bool streaming;
	bool frame_inflight;
	bool frame_dirty;
	/*
	 * Between atomic_begin and atomic_flush the registers are half written:
	 * a kick then starts the overlay on the previous flushed state, which
	 * may still point at a framebuffer that is already gone (probe 149).
	 */
	bool updating;
	/*
	 * The last flush was held back because no plane was staged: the
	 * latched registers may still point at a framebuffer that is already
	 * gone, so no kick may start the overlay until a plane is flushed.
	 * crtc->state cannot tell: it is swapped before the registers are
	 * written (probe 151).
	 */
	bool hw_empty;
	unsigned long frame_kicked;
	spinlock_t frame_lock;

	struct page *blt_page;
	size_t blt_size;
	dma_addr_t blt_dma;
	uint64_t blt_iova;
	bool enabled;

	/* which mixer/encoder we route output to: */
	int mixer;

	struct {
		spinlock_t lock;
		bool stale;
		uint32_t width, height;
		uint32_t x, y;

		/* next cursor to scan-out: */
		uint32_t next_iova;
		struct drm_gem_object *next_bo;

		/* current cursor being scanned out: */
		struct drm_gem_object *scanout_bo;
	} cursor;


	/* if there is a pending flip, these will be non-null: */
	struct drm_pending_vblank_event *event;

	/* Bits have been flushed at the last commit,
	 * used to decide if a vsync has happened since last commit.
	 */
	u32 flushed_mask;

#define PENDING_CURSOR 0x1
#define PENDING_FLIP   0x2
	atomic_t pending;

	/* for unref'ing cursor bo's after scanout completes: */
	struct drm_flip_work unref_cursor_work;

	struct mdp_irq vblank;
	struct mdp_irq err;
	struct mdp_irq overlay_done;
};
#define to_mdp4_crtc(x) container_of(x, struct mdp4_crtc, base)

static struct mdp4_kms *get_kms(struct drm_crtc *crtc)
{
	struct msm_drm_private *priv = crtc->dev->dev_private;
	return to_mdp4_kms(to_mdp_kms(priv->kms));
}

static void request_pending(struct drm_crtc *crtc, uint32_t pending)
{
	struct mdp4_crtc *mdp4_crtc = to_mdp4_crtc(crtc);

	atomic_or(pending, &mdp4_crtc->pending);
	mdp_irq_register(&get_kms(crtc)->base, &mdp4_crtc->vblank);
}

static void crtc_flush(struct drm_crtc *crtc)
{
	struct mdp4_crtc *mdp4_crtc = to_mdp4_crtc(crtc);
	struct mdp4_kms *mdp4_kms = get_kms(crtc);
	struct drm_plane *plane;
	uint32_t flush = 0;

	drm_atomic_crtc_for_each_plane(plane, crtc) {
		enum mdp4_pipe pipe_id = mdp4_plane_pipe(plane);
		flush |= pipe2flush(pipe_id);
	}

	/*
	 * A command-mode overlay kicked with nothing staged never reports done
	 * and answers no later kick (probe 149). Leave an empty frame unflushed:
	 * nothing kicks the overlay while it is empty, and the next frame with a
	 * plane flushes the mixer together with its pipe.
	 */
	if (mdp4_crtc->cmd_mode) {
		unsigned long flags;

		spin_lock_irqsave(&mdp4_crtc->frame_lock, flags);
		mdp4_crtc->hw_empty = !flush;
		spin_unlock_irqrestore(&mdp4_crtc->frame_lock, flags);
	}
	if (mdp4_crtc->cmd_mode && !flush) {
		DBG("%s: flush: empty, held back", mdp4_crtc->name);
		mdp4_crtc->flushed_mask = 0;
		return;
	}

	flush |= ovlp2flush(mdp4_crtc->ovlp);

	DBG("%s: flush=%08x", mdp4_crtc->name, flush);

	mdp4_crtc->flushed_mask = flush;

	mdp4_write(mdp4_kms, REG_MDP4_OVERLAY_FLUSH, flush);
}

/* if file!=NULL, this is preclose potential cancel-flip path */
static void complete_flip(struct drm_crtc *crtc, struct drm_file *file)
{
	struct mdp4_crtc *mdp4_crtc = to_mdp4_crtc(crtc);
	struct drm_device *dev = crtc->dev;
	struct drm_pending_vblank_event *event;
	unsigned long flags;

	spin_lock_irqsave(&dev->event_lock, flags);
	event = mdp4_crtc->event;
	if (event) {
		mdp4_crtc->event = NULL;
		DBG("%s: send event: %p", mdp4_crtc->name, event);
		drm_crtc_send_vblank_event(crtc, event);
	}
	spin_unlock_irqrestore(&dev->event_lock, flags);
}

static void unref_cursor_worker(struct drm_flip_work *work, void *val)
{
	struct mdp4_crtc *mdp4_crtc =
		container_of(work, struct mdp4_crtc, unref_cursor_work);
	struct mdp4_kms *mdp4_kms = get_kms(&mdp4_crtc->base);
	struct msm_kms *kms = &mdp4_kms->base.base;

	msm_gem_unpin_iova(val, kms->vm);
	drm_gem_object_put(val);
}

/* statically (for now) map planes to mixer stage (z-order): */
static const int idxs[] = {
		[VG1]  = 1,
		[VG2]  = 2,
		[RGB1] = 0,
		[RGB2] = 0,
		[RGB3] = 0,
		[VG3]  = 3,
		[VG4]  = 4,

};

/* setup mixer config, for which we need to consider all crtc's and
 * the planes attached to them
 *
 * TODO may possibly need some extra locking here
 */
static void setup_mixer(struct mdp4_kms *mdp4_kms)
{
	struct drm_mode_config *config = &mdp4_kms->dev->mode_config;
	struct drm_crtc *crtc;
	uint32_t mixer_cfg = 0;
	static const enum mdp_mixer_stage_id stages[] = {
			STAGE_BASE, STAGE0, STAGE1, STAGE2, STAGE3,
	};

	list_for_each_entry(crtc, &config->crtc_list, head) {
		struct mdp4_crtc *mdp4_crtc = to_mdp4_crtc(crtc);
		struct drm_plane *plane;

		drm_atomic_crtc_for_each_plane(plane, crtc) {
			enum mdp4_pipe pipe_id = mdp4_plane_pipe(plane);
			int idx = idxs[pipe_id];
			mixer_cfg = mixercfg(mixer_cfg, mdp4_crtc->mixer,
					pipe_id, stages[idx]);
		}
	}

	mdp4_write(mdp4_kms, REG_MDP4_LAYERMIXER_IN_CFG, mixer_cfg);
}

static void blend_setup(struct drm_crtc *crtc)
{
	struct mdp4_crtc *mdp4_crtc = to_mdp4_crtc(crtc);
	struct mdp4_kms *mdp4_kms = get_kms(crtc);
	struct drm_plane *plane;
	int i, ovlp = mdp4_crtc->ovlp;
	bool alpha[4]= { false, false, false, false };

	mdp4_write(mdp4_kms, REG_MDP4_OVLP_TRANSP_LOW0(ovlp), 0);
	mdp4_write(mdp4_kms, REG_MDP4_OVLP_TRANSP_LOW1(ovlp), 0);
	mdp4_write(mdp4_kms, REG_MDP4_OVLP_TRANSP_HIGH0(ovlp), 0);
	mdp4_write(mdp4_kms, REG_MDP4_OVLP_TRANSP_HIGH1(ovlp), 0);

	drm_atomic_crtc_for_each_plane(plane, crtc) {
		enum mdp4_pipe pipe_id = mdp4_plane_pipe(plane);
		int idx = idxs[pipe_id];
		if (idx > 0) {
			const struct msm_format *format =
					msm_framebuffer_format(plane->state->fb);
			alpha[idx-1] = format->alpha_enable;
		}
	}

	for (i = 0; i < 4; i++) {
		uint32_t op;

		if (alpha[i]) {
			op = MDP4_OVLP_STAGE_OP_FG_ALPHA(FG_PIXEL) |
					MDP4_OVLP_STAGE_OP_BG_ALPHA(FG_PIXEL) |
					MDP4_OVLP_STAGE_OP_BG_INV_ALPHA;
		} else {
			op = MDP4_OVLP_STAGE_OP_FG_ALPHA(FG_CONST) |
					MDP4_OVLP_STAGE_OP_BG_ALPHA(BG_CONST);
		}

		mdp4_write(mdp4_kms, REG_MDP4_OVLP_STAGE_FG_ALPHA(ovlp, i), 0xff);
		mdp4_write(mdp4_kms, REG_MDP4_OVLP_STAGE_BG_ALPHA(ovlp, i), 0x00);
		mdp4_write(mdp4_kms, REG_MDP4_OVLP_STAGE_OP(ovlp, i), op);
		mdp4_write(mdp4_kms, REG_MDP4_OVLP_STAGE_CO3(ovlp, i), 1);
		mdp4_write(mdp4_kms, REG_MDP4_OVLP_STAGE_TRANSP_LOW0(ovlp, i), 0);
		mdp4_write(mdp4_kms, REG_MDP4_OVLP_STAGE_TRANSP_LOW1(ovlp, i), 0);
		mdp4_write(mdp4_kms, REG_MDP4_OVLP_STAGE_TRANSP_HIGH0(ovlp, i), 0);
		mdp4_write(mdp4_kms, REG_MDP4_OVLP_STAGE_TRANSP_HIGH1(ovlp, i), 0);
	}

	setup_mixer(mdp4_kms);
}

static void mdp4_crtc_setup_blt(struct drm_crtc *crtc);

static void mdp4_crtc_mode_set_nofb(struct drm_crtc *crtc)
{
	struct mdp4_crtc *mdp4_crtc = to_mdp4_crtc(crtc);
	struct mdp4_kms *mdp4_kms = get_kms(crtc);
	enum mdp4_dma dma = mdp4_crtc->dma;
	int ovlp = mdp4_crtc->ovlp;
	struct drm_display_mode *mode;

	if (WARN_ON(!crtc->state))
		return;

	mode = &crtc->state->adjusted_mode;

	DBG("%s: set mode: " DRM_MODE_FMT,
			mdp4_crtc->name, DRM_MODE_ARG(mode));

	mdp4_write(mdp4_kms, REG_MDP4_DMA_SRC_SIZE(dma),
			MDP4_DMA_SRC_SIZE_WIDTH(mode->hdisplay) |
			MDP4_DMA_SRC_SIZE_HEIGHT(mode->vdisplay));

	/* take data from pipe: */
	mdp4_write(mdp4_kms, REG_MDP4_DMA_SRC_BASE(dma), 0);
	mdp4_write(mdp4_kms, REG_MDP4_DMA_SRC_STRIDE(dma), 0);
	mdp4_write(mdp4_kms, REG_MDP4_DMA_DST_SIZE(dma),
			MDP4_DMA_DST_SIZE_WIDTH(0) |
			MDP4_DMA_DST_SIZE_HEIGHT(0));

	mdp4_write(mdp4_kms, REG_MDP4_OVLP_BASE(ovlp), 0);
	mdp4_write(mdp4_kms, REG_MDP4_OVLP_SIZE(ovlp),
			MDP4_OVLP_SIZE_WIDTH(mode->hdisplay) |
			MDP4_OVLP_SIZE_HEIGHT(mode->vdisplay));
	mdp4_write(mdp4_kms, REG_MDP4_OVLP_STRIDE(ovlp), 0);

	mdp4_write(mdp4_kms, REG_MDP4_OVLP_CFG(ovlp), 1);

	if (dma == DMA_E) {
		mdp4_write(mdp4_kms, REG_MDP4_DMA_E_QUANT(0), 0x00ff0000);
		mdp4_write(mdp4_kms, REG_MDP4_DMA_E_QUANT(1), 0x00ff0000);
		mdp4_write(mdp4_kms, REG_MDP4_DMA_E_QUANT(2), 0x00ff0000);
	}

	mdp4_crtc_setup_blt(crtc);
}

/*
 * The pages are not unmapped here: the IOMMU domain is torn down first
 * (mdp4_destroy), and the device is already off by then.
 */
static void mdp4_crtc_free_blt(struct drm_device *dev, void *ptr)
{
	struct mdp4_crtc *mdp4_crtc = ptr;

	if (!mdp4_crtc->blt_page)
		return;

	dma_unmap_page(dev->dev, mdp4_crtc->blt_dma, mdp4_crtc->blt_size,
		       DMA_BIDIRECTIONAL);
	free_contig_range(page_to_pfn(mdp4_crtc->blt_page),
			  mdp4_crtc->blt_size >> PAGE_SHIFT);
}

/*
 * The overlay processor writes the BLT buffer without going through the
 * IOMMU: the address in OVLP_BASE reaches memory as a physical address, while
 * the DMA engine reads it through the IOMMU. One physically contiguous buffer
 * mapped 1:1 serves both, so the same value is right for either path.
 *
 * Prefer the "memory-region" of the device: a no-map region has no kernel
 * mapping, so no stale cache line can be evicted over the overlay's output and
 * the allocation cannot fail on fragmented memory. Without one, take a
 * contiguous block from CMA; the CPU never touches it, and mapping it for DMA
 * once writes back and invalidates whatever the previous owner left cached.
 */
static int mdp4_crtc_blt_from_region(struct device *dev, size_t size,
				     phys_addr_t *phys)
{
	struct device_node *np = of_parse_phandle(dev->of_node, "memory-region", 0);
	struct resource res;
	int ret;

	if (!np)
		return -ENODEV;

	ret = of_address_to_resource(np, 0, &res);
	of_node_put(np);
	if (ret)
		return ret;

	if (resource_size(&res) < size || !IS_ALIGNED(res.start, SZ_1M)) {
		dev_err(dev, "memory-region %pR does not fit a %zu byte BLT buffer\n",
			&res, size);
		return -EINVAL;
	}

	*phys = res.start;
	return 0;
}

static int mdp4_crtc_alloc_blt(struct drm_crtc *crtc, size_t size)
{
	struct mdp4_crtc *mdp4_crtc = to_mdp4_crtc(crtc);
	struct device *dev = crtc->dev->dev;
	struct iommu_domain *domain = iommu_get_domain_for_dev(dev);
	phys_addr_t phys;
	int ret;

	if (!domain)
		return -ENODEV;

	size = ALIGN(size, SZ_1M);

	ret = mdp4_crtc_blt_from_region(dev, size, &phys);
	if (ret == -ENODEV) {
		ret = drmm_add_action_or_reset(crtc->dev, mdp4_crtc_free_blt, mdp4_crtc);
		if (ret)
			return ret;

		mdp4_crtc->blt_page = alloc_contig_pages(size >> PAGE_SHIFT, GFP_KERNEL,
							 numa_node_id(), NULL);
		if (!mdp4_crtc->blt_page) {
			dev_err(dev, "no contiguous memory for a %zu byte BLT buffer\n", size);
			return -ENOMEM;
		}
		mdp4_crtc->blt_size = size;

		mdp4_crtc->blt_dma = dma_map_page(dev, mdp4_crtc->blt_page, 0, size,
						  DMA_BIDIRECTIONAL);
		if (dma_mapping_error(dev, mdp4_crtc->blt_dma)) {
			free_contig_range(page_to_pfn(mdp4_crtc->blt_page),
					  size >> PAGE_SHIFT);
			mdp4_crtc->blt_page = NULL;
			return -ENOMEM;
		}

		phys = page_to_phys(mdp4_crtc->blt_page);
	} else if (ret) {
		return ret;
	}

	ret = iommu_map(domain, phys, phys, size, IOMMU_READ | IOMMU_WRITE, GFP_KERNEL);
	if (ret) {
		dev_err(dev, "failed to map the BLT buffer: %d\n", ret);
		return ret;
	}

	mdp4_crtc->blt_iova = phys;
	return 0;
}

/*
 * A command-mode panel is fed from memory: the overlay processor blends into a
 * buffer (BLT, on demand) and the DMA engine reads that buffer out to DSI.
 * Downstream does the same with an RGB888 write-back buffer. The mainline
 * video path leaves both base registers at zero.
 */
static void mdp4_crtc_setup_blt(struct drm_crtc *crtc)
{
	struct mdp4_crtc *mdp4_crtc = to_mdp4_crtc(crtc);
	struct mdp4_kms *mdp4_kms = get_kms(crtc);
	struct drm_display_mode *mode;
	int ovlp = mdp4_crtc->ovlp;
	enum mdp4_dma dma = mdp4_crtc->dma;
	uint32_t stride, opmode;

	if (!mdp4_crtc->cmd_mode || !crtc->state)
		return;

	mode = &crtc->state->adjusted_mode;
	if (!mode->hdisplay || !mode->vdisplay)
		return;

	stride = mode->hdisplay * 3;

	if (!mdp4_crtc->blt_iova && mdp4_crtc_alloc_blt(crtc, stride * mode->vdisplay))
		return;

	mdp4_write(mdp4_kms, REG_MDP4_OVLP_BASE(ovlp), mdp4_crtc->blt_iova);
	mdp4_write(mdp4_kms, REG_MDP4_OVLP_STRIDE(ovlp), stride);
	mdp4_write(mdp4_kms, REG_MDP4_OVLP_CFG(ovlp) + 0x18, mdp4_crtc->blt_iova);
	mdp4_write(mdp4_kms, REG_MDP4_OVLP_SIZE(ovlp), (mode->vdisplay << 16) | mode->hdisplay);
	mdp4_write(mdp4_kms, REG_MDP4_OVLP_CFG(ovlp), 0x08);
	opmode = mdp4_read(mdp4_kms, REG_MDP4_OVLP_OPMODE(ovlp)) & 0x4;
	mdp4_write(mdp4_kms, REG_MDP4_OVLP_OPMODE(ovlp), opmode);

	mdp4_write(mdp4_kms, REG_MDP4_DMA_SRC_BASE(dma), mdp4_crtc->blt_iova);
	mdp4_write(mdp4_kms, REG_MDP4_DMA_SRC_STRIDE(dma), stride);
}

static void mdp4_crtc_atomic_disable(struct drm_crtc *crtc,
				     struct drm_atomic_state *state)
{
	struct mdp4_crtc *mdp4_crtc = to_mdp4_crtc(crtc);
	struct mdp4_kms *mdp4_kms = get_kms(crtc);
	unsigned long flags;

	DBG("%s", mdp4_crtc->name);

	if (WARN_ON(!mdp4_crtc->enabled))
		return;

	/* Disable/save vblank irq handling before power is disabled */
	drm_crtc_vblank_off(crtc);
	mdp4_crtc->enabled = false;
	cancel_delayed_work_sync(&mdp4_crtc->refresh_work);

	mdp_irq_unregister(&mdp4_kms->base, &mdp4_crtc->err);
	mdp4_disable(mdp4_kms);

	if (crtc->state->event && !crtc->state->active) {
		WARN_ON(mdp4_crtc->event);
		spin_lock_irqsave(&mdp4_kms->dev->event_lock, flags);
		drm_crtc_send_vblank_event(crtc, crtc->state->event);
		crtc->state->event = NULL;
		spin_unlock_irqrestore(&mdp4_kms->dev->event_lock, flags);
	}

}

static void mdp4_crtc_atomic_enable(struct drm_crtc *crtc,
				    struct drm_atomic_state *state)
{
	struct mdp4_crtc *mdp4_crtc = to_mdp4_crtc(crtc);
	struct mdp4_kms *mdp4_kms = get_kms(crtc);

	DBG("%s", mdp4_crtc->name);

	if (WARN_ON(mdp4_crtc->enabled))
		return;

	mdp4_enable(mdp4_kms);

	/* Restore vblank irq handling after power is enabled */
	drm_crtc_vblank_on(crtc);

	mdp_irq_register(&mdp4_kms->base, &mdp4_crtc->err);

	crtc_flush(crtc);

	mdp4_crtc->enabled = true;
}

static int mdp4_crtc_atomic_check(struct drm_crtc *crtc,
		struct drm_atomic_state *state)
{
	struct mdp4_crtc *mdp4_crtc = to_mdp4_crtc(crtc);
	DBG("%s: check", mdp4_crtc->name);
	// TODO anything else to check?
	return 0;
}

static void mdp4_crtc_atomic_begin(struct drm_crtc *crtc,
				   struct drm_atomic_state *state)
{
	struct mdp4_crtc *mdp4_crtc = to_mdp4_crtc(crtc);
	unsigned long flags;

	spin_lock_irqsave(&mdp4_crtc->frame_lock, flags);
	mdp4_crtc->updating = true;
	spin_unlock_irqrestore(&mdp4_crtc->frame_lock, flags);

	DBG("%s: begin", mdp4_crtc->name);
}

static void mdp4_crtc_vblank_irq(struct mdp_irq *irq, uint32_t irqstatus);

/*
 * With no plane staged the overlay processor never reports done, so neither
 * DMA_P_DONE nor the flip event would ever follow: closing modetest removed its
 * framebuffer, the commit that disabled the plane waited forever, and every
 * commit after it timed out in flip_done (probe 146). The panel keeps its last
 * frame in its own memory; finish the empty frame here as the interrupt would.
 */
static void mdp4_crtc_frame_empty(struct drm_crtc *crtc)
{
	struct mdp4_crtc *mdp4_crtc = to_mdp4_crtc(crtc);
	unsigned long flags;

	local_irq_save(flags);
	mdp4_crtc_vblank_irq(&mdp4_crtc->vblank, 0);
	drm_crtc_handle_vblank(crtc);
	mdp4_crtc_frame_done(crtc);
	local_irq_restore(flags);
}

/*
 * Command mode panels only get a frame when the overlay processor runs and its
 * result is then pushed through the DMA engine.
 */
static void mdp4_crtc_kick_cmd(struct drm_crtc *crtc)
{
	struct mdp4_crtc *mdp4_crtc = to_mdp4_crtc(crtc);
	unsigned long flags;

	if (!mdp4_crtc->cmd_mode || !mdp4_crtc->blt_iova)
		return;

	/*
	 * One frame at a time: a second kick while the DMA still streams the
	 * first one would corrupt it. Remember the request and replay it once
	 * DMA_P_DONE arrives; a lost DONE only blocks for 100 ms.
	 */
	spin_lock_irqsave(&mdp4_crtc->frame_lock, flags);
	if (!mdp4_crtc->streaming) {
		spin_unlock_irqrestore(&mdp4_crtc->frame_lock, flags);
		DBG("%s: kick: not streaming", mdp4_crtc->name);
		return;
	}
	if (mdp4_crtc->updating) {
		mdp4_crtc->frame_dirty = true;
		spin_unlock_irqrestore(&mdp4_crtc->frame_lock, flags);
		DBG("%s: kick: updating", mdp4_crtc->name);
		return;
	}
	if (mdp4_crtc->frame_inflight &&
	    !time_after(jiffies, mdp4_crtc->frame_kicked + HZ / 10)) {
		mdp4_crtc->frame_dirty = true;
		spin_unlock_irqrestore(&mdp4_crtc->frame_lock, flags);
		DBG("%s: kick: deferred", mdp4_crtc->name);
		return;
	}
	/*
	 * An empty frame waits for the one in flight like any other: finishing
	 * it early let the next kick hit a DMA still streaming and hung the
	 * overlay processor (probe 147, modetest's RMFB 56 ms after its flip).
	 */
	if (mdp4_crtc->hw_empty) {
		mdp4_crtc->frame_dirty = false;
		spin_unlock_irqrestore(&mdp4_crtc->frame_lock, flags);
		DBG("%s: kick: empty", mdp4_crtc->name);
		mdp4_crtc_frame_empty(crtc);
		return;
	}
	mdp4_crtc->frame_inflight = true;
	mdp4_crtc->frame_dirty = false;
	mdp4_crtc->frame_kicked = jiffies;
	spin_unlock_irqrestore(&mdp4_crtc->frame_lock, flags);

	mdp_irq_register(&get_kms(crtc)->base, &mdp4_crtc->vblank);
	mdp_irq_register(&get_kms(crtc)->base, &mdp4_crtc->overlay_done);
	DBG("%s: kick: flush=%08x", mdp4_crtc->name,
	    mdp4_read(get_kms(crtc), REG_MDP4_OVERLAY_FLUSH));
	mdp4_write(get_kms(crtc), REG_MDP4_OVLP0_KICK, 0);
}

static void mdp4_crtc_refresh_work(struct work_struct *work)
{
	struct mdp4_crtc *mdp4_crtc = container_of(to_delayed_work(work),
						   struct mdp4_crtc, refresh_work);

	if (mdp4_crtc->enabled)
		mdp4_crtc_kick_cmd(&mdp4_crtc->base);
}

/* Called from the MDP interrupt handler when DMA_P finished a frame. */
void mdp4_crtc_frame_done(struct drm_crtc *crtc)
{
	struct mdp4_crtc *mdp4_crtc = to_mdp4_crtc(crtc);
	bool again;

	if (!mdp4_crtc->cmd_mode)
		return;

	spin_lock(&mdp4_crtc->frame_lock);
	mdp4_crtc->frame_inflight = false;
	again = mdp4_crtc->streaming &&
		(mdp4_crtc->frame_dirty || mdp4_crtc->vblank_wanted);
	spin_unlock(&mdp4_crtc->frame_lock);

	if (again)
		schedule_delayed_work(&mdp4_crtc->refresh_work,
				      msecs_to_jiffies(16));
}

/*
 * Called by the encoder before it lets go of the DSI host: no new frame, and
 * the one in flight finishes first. Closing modetest disabled the CRTC with a
 * frame on its way to the panel; afterwards the overlay processor answered no
 * kick and raised no interrupt until the next reset (probe 145).
 */
void mdp4_crtc_stop_cmd(struct drm_crtc *crtc)
{
	struct mdp4_crtc *mdp4_crtc = to_mdp4_crtc(crtc);
	unsigned long flags;
	int i;

	if (!mdp4_crtc->cmd_mode)
		return;

	spin_lock_irqsave(&mdp4_crtc->frame_lock, flags);
	mdp4_crtc->streaming = false;
	spin_unlock_irqrestore(&mdp4_crtc->frame_lock, flags);
	cancel_delayed_work_sync(&mdp4_crtc->refresh_work);

	for (i = 0; i < 10 && READ_ONCE(mdp4_crtc->frame_inflight); i++)
		msleep(10);
	if (READ_ONCE(mdp4_crtc->frame_inflight))
		dev_warn(crtc->dev->dev, "%s: frame still in flight at stop\n",
			 mdp4_crtc->name);

	spin_lock_irqsave(&mdp4_crtc->frame_lock, flags);
	mdp4_crtc->frame_inflight = false;
	mdp4_crtc->frame_dirty = false;
	spin_unlock_irqrestore(&mdp4_crtc->frame_lock, flags);
}

/* Called with the drm vblank refcount going 0 <-> 1. */
void mdp4_crtc_vblank_wanted(struct drm_crtc *crtc, bool wanted)
{
	struct mdp4_crtc *mdp4_crtc = to_mdp4_crtc(crtc);

	mdp4_crtc->vblank_wanted = wanted;
	if (wanted && mdp4_crtc->cmd_mode)
		schedule_delayed_work(&mdp4_crtc->refresh_work, 0);
}

static void mdp4_crtc_atomic_flush(struct drm_crtc *crtc,
				   struct drm_atomic_state *state)
{
	struct mdp4_crtc *mdp4_crtc = to_mdp4_crtc(crtc);
	struct drm_device *dev = crtc->dev;
	unsigned long flags;

	DBG("%s: event: %p", mdp4_crtc->name, crtc->state->event);

	WARN_ON(mdp4_crtc->event);

	spin_lock_irqsave(&dev->event_lock, flags);
	mdp4_crtc->event = crtc->state->event;
	crtc->state->event = NULL;
	spin_unlock_irqrestore(&dev->event_lock, flags);

	blend_setup(crtc);
	crtc_flush(crtc);
	request_pending(crtc, PENDING_FLIP);

	spin_lock_irqsave(&mdp4_crtc->frame_lock, flags);
	mdp4_crtc->updating = false;
	spin_unlock_irqrestore(&mdp4_crtc->frame_lock, flags);

	mdp4_crtc_kick_cmd(crtc);
}

#define CURSOR_WIDTH 64
#define CURSOR_HEIGHT 64

/* called from IRQ to update cursor related registers (if needed).  The
 * cursor registers, other than x/y position, appear not to be double
 * buffered, and changing them other than from vblank seems to trigger
 * underflow.
 */
static void update_cursor(struct drm_crtc *crtc)
{
	struct mdp4_crtc *mdp4_crtc = to_mdp4_crtc(crtc);
	struct mdp4_kms *mdp4_kms = get_kms(crtc);
	struct msm_kms *kms = &mdp4_kms->base.base;
	enum mdp4_dma dma = mdp4_crtc->dma;
	unsigned long flags;

	spin_lock_irqsave(&mdp4_crtc->cursor.lock, flags);
	if (mdp4_crtc->cursor.stale) {
		struct drm_gem_object *next_bo = mdp4_crtc->cursor.next_bo;
		struct drm_gem_object *prev_bo = mdp4_crtc->cursor.scanout_bo;
		uint64_t iova = mdp4_crtc->cursor.next_iova;

		if (next_bo) {
			/* take a obj ref + iova ref when we start scanning out: */
			drm_gem_object_get(next_bo);
			msm_gem_get_and_pin_iova(next_bo, kms->vm, &iova);

			/* enable cursor: */
			mdp4_write(mdp4_kms, REG_MDP4_DMA_CURSOR_SIZE(dma),
					MDP4_DMA_CURSOR_SIZE_WIDTH(mdp4_crtc->cursor.width) |
					MDP4_DMA_CURSOR_SIZE_HEIGHT(mdp4_crtc->cursor.height));
			mdp4_write(mdp4_kms, REG_MDP4_DMA_CURSOR_BASE(dma), iova);
			mdp4_write(mdp4_kms, REG_MDP4_DMA_CURSOR_BLEND_CONFIG(dma),
					MDP4_DMA_CURSOR_BLEND_CONFIG_FORMAT(CURSOR_ARGB) |
					MDP4_DMA_CURSOR_BLEND_CONFIG_CURSOR_EN);
		} else {
			/* disable cursor: */
			mdp4_write(mdp4_kms, REG_MDP4_DMA_CURSOR_BASE(dma),
					mdp4_kms->blank_cursor_iova);
		}

		/* and drop the iova ref + obj rev when done scanning out: */
		if (prev_bo)
			drm_flip_work_queue(&mdp4_crtc->unref_cursor_work, prev_bo);

		mdp4_crtc->cursor.scanout_bo = next_bo;
		mdp4_crtc->cursor.stale = false;
	}

	mdp4_write(mdp4_kms, REG_MDP4_DMA_CURSOR_POS(dma),
			MDP4_DMA_CURSOR_POS_X(mdp4_crtc->cursor.x) |
			MDP4_DMA_CURSOR_POS_Y(mdp4_crtc->cursor.y));

	spin_unlock_irqrestore(&mdp4_crtc->cursor.lock, flags);
}

static int mdp4_crtc_cursor_set(struct drm_crtc *crtc,
		struct drm_file *file_priv, uint32_t handle,
		uint32_t width, uint32_t height)
{
	struct mdp4_crtc *mdp4_crtc = to_mdp4_crtc(crtc);
	struct mdp4_kms *mdp4_kms = get_kms(crtc);
	struct msm_kms *kms = &mdp4_kms->base.base;
	struct drm_device *dev = crtc->dev;
	struct drm_gem_object *cursor_bo, *old_bo;
	unsigned long flags;
	uint64_t iova;
	int ret;

	if ((width > CURSOR_WIDTH) || (height > CURSOR_HEIGHT)) {
		DRM_DEV_ERROR(dev->dev, "bad cursor size: %dx%d\n", width, height);
		return -EINVAL;
	}

	if (handle) {
		cursor_bo = drm_gem_object_lookup(file_priv, handle);
		if (!cursor_bo)
			return -ENOENT;
	} else {
		cursor_bo = NULL;
	}

	if (cursor_bo) {
		ret = msm_gem_get_and_pin_iova(cursor_bo, kms->vm, &iova);
		if (ret)
			goto fail;
	} else {
		iova = 0;
	}

	spin_lock_irqsave(&mdp4_crtc->cursor.lock, flags);
	old_bo = mdp4_crtc->cursor.next_bo;
	mdp4_crtc->cursor.next_bo   = cursor_bo;
	mdp4_crtc->cursor.next_iova = iova;
	mdp4_crtc->cursor.width     = width;
	mdp4_crtc->cursor.height    = height;
	mdp4_crtc->cursor.stale     = true;
	spin_unlock_irqrestore(&mdp4_crtc->cursor.lock, flags);

	if (old_bo) {
		/* drop our previous reference: */
		drm_flip_work_queue(&mdp4_crtc->unref_cursor_work, old_bo);
	}

	request_pending(crtc, PENDING_CURSOR);

	return 0;

fail:
	drm_gem_object_put(cursor_bo);
	return ret;
}

static int mdp4_crtc_cursor_move(struct drm_crtc *crtc, int x, int y)
{
	struct mdp4_crtc *mdp4_crtc = to_mdp4_crtc(crtc);
	unsigned long flags;

	spin_lock_irqsave(&mdp4_crtc->cursor.lock, flags);
	mdp4_crtc->cursor.x = x;
	mdp4_crtc->cursor.y = y;
	spin_unlock_irqrestore(&mdp4_crtc->cursor.lock, flags);

	crtc_flush(crtc);
	request_pending(crtc, PENDING_CURSOR);

	return 0;
}

static const struct drm_crtc_funcs mdp4_crtc_funcs = {
	.set_config = drm_atomic_helper_set_config,
	.page_flip = drm_atomic_helper_page_flip,
	.cursor_set = mdp4_crtc_cursor_set,
	.cursor_move = mdp4_crtc_cursor_move,
	.reset = drm_atomic_helper_crtc_reset,
	.atomic_duplicate_state = drm_atomic_helper_crtc_duplicate_state,
	.atomic_destroy_state = drm_atomic_helper_crtc_destroy_state,
	.enable_vblank  = msm_crtc_enable_vblank,
	.disable_vblank = msm_crtc_disable_vblank,
};

static const struct drm_crtc_helper_funcs mdp4_crtc_helper_funcs = {
	.mode_set_nofb = mdp4_crtc_mode_set_nofb,
	.atomic_check = mdp4_crtc_atomic_check,
	.atomic_begin = mdp4_crtc_atomic_begin,
	.atomic_flush = mdp4_crtc_atomic_flush,
	.atomic_enable = mdp4_crtc_atomic_enable,
	.atomic_disable = mdp4_crtc_atomic_disable,
};

static void mdp4_crtc_vblank_irq(struct mdp_irq *irq, uint32_t irqstatus)
{
	struct mdp4_crtc *mdp4_crtc = container_of(irq, struct mdp4_crtc, vblank);
	struct drm_crtc *crtc = &mdp4_crtc->base;
	struct msm_drm_private *priv = crtc->dev->dev_private;
	unsigned pending;

	mdp_irq_unregister(&get_kms(crtc)->base, &mdp4_crtc->vblank);

	pending = atomic_xchg(&mdp4_crtc->pending, 0);

	if (pending & PENDING_FLIP) {
		complete_flip(crtc, NULL);
	}

	if (pending & PENDING_CURSOR) {
		update_cursor(crtc);
		drm_flip_work_commit(&mdp4_crtc->unref_cursor_work, priv->kms->wq);
	}
}

static void mdp4_crtc_overlay_done_irq(struct mdp_irq *irq, uint32_t irqstatus)
{
	struct mdp4_crtc *mdp4_crtc = container_of(irq, struct mdp4_crtc, overlay_done);
	struct drm_crtc *crtc = &mdp4_crtc->base;

	mdp_irq_unregister(&get_kms(crtc)->base, &mdp4_crtc->overlay_done);
	DBG("%s: overlay done", mdp4_crtc->name);
	mdp4_write(get_kms(crtc), REG_MDP4_DMA_P_KICK, 0);
}

static void mdp4_crtc_err_irq(struct mdp_irq *irq, uint32_t irqstatus)
{
	struct mdp4_crtc *mdp4_crtc = container_of(irq, struct mdp4_crtc, err);
	struct drm_crtc *crtc = &mdp4_crtc->base;
	DBG("%s: error: %08x", mdp4_crtc->name, irqstatus);
	crtc_flush(crtc);
}

static void mdp4_crtc_wait_for_flush_done(struct drm_crtc *crtc)
{
	struct drm_device *dev = crtc->dev;
	struct mdp4_crtc *mdp4_crtc = to_mdp4_crtc(crtc);
	struct mdp4_kms *mdp4_kms = get_kms(crtc);
	wait_queue_head_t *queue = drm_crtc_vblank_waitqueue(crtc);
	int ret;

	ret = drm_crtc_vblank_get(crtc);
	if (ret)
		return;

	ret = wait_event_timeout(*queue,
		!(mdp4_read(mdp4_kms, REG_MDP4_OVERLAY_FLUSH) &
			mdp4_crtc->flushed_mask),
		msecs_to_jiffies(50));
	if (ret <= 0)
		dev_warn(dev->dev, "vblank time out, crtc=%s\n", mdp4_crtc->base.name);

	mdp4_crtc->flushed_mask = 0;

	drm_crtc_vblank_put(crtc);
}

uint32_t mdp4_crtc_vblank(struct drm_crtc *crtc)
{
	struct mdp4_crtc *mdp4_crtc = to_mdp4_crtc(crtc);
	return mdp4_crtc->vblank.irqmask;
}

/* set dma config, ie. the format the encoder wants. */
void mdp4_crtc_set_config(struct drm_crtc *crtc, uint32_t config)
{
	struct mdp4_crtc *mdp4_crtc = to_mdp4_crtc(crtc);
	struct mdp4_kms *mdp4_kms = get_kms(crtc);

	mdp4_write(mdp4_kms, REG_MDP4_DMA_CONFIG(mdp4_crtc->dma), config);
}

/* set interface for routing crtc->encoder: */
void mdp4_crtc_set_intf(struct drm_crtc *crtc, enum mdp4_intf intf, int mixer)
{
	struct mdp4_crtc *mdp4_crtc = to_mdp4_crtc(crtc);
	struct mdp4_kms *mdp4_kms = get_kms(crtc);
	uint32_t intf_sel;

	mdp4_crtc->cmd_mode = intf == INTF_DSI_CMD;

	intf_sel = mdp4_read(mdp4_kms, REG_MDP4_DISP_INTF_SEL);

	switch (mdp4_crtc->dma) {
	case DMA_P:
		intf_sel &= ~MDP4_DISP_INTF_SEL_PRIM__MASK;
		intf_sel |= MDP4_DISP_INTF_SEL_PRIM(intf);
		break;
	case DMA_S:
		intf_sel &= ~MDP4_DISP_INTF_SEL_SEC__MASK;
		intf_sel |= MDP4_DISP_INTF_SEL_SEC(intf);
		break;
	case DMA_E:
		intf_sel &= ~MDP4_DISP_INTF_SEL_EXT__MASK;
		intf_sel |= MDP4_DISP_INTF_SEL_EXT(intf);
		break;
	}

	if (intf == INTF_DSI_VIDEO) {
		intf_sel &= ~MDP4_DISP_INTF_SEL_DSI_CMD;
		intf_sel |= MDP4_DISP_INTF_SEL_DSI_VIDEO;
	} else if (intf == INTF_DSI_CMD) {
		intf_sel &= ~MDP4_DISP_INTF_SEL_DSI_VIDEO;
		intf_sel |= MDP4_DISP_INTF_SEL_DSI_CMD;
	}

	mdp4_crtc->mixer = mixer;

	blend_setup(crtc);

	DBG("%s: intf_sel=%08x", mdp4_crtc->name, intf_sel);

	mdp4_write(mdp4_kms, REG_MDP4_DISP_INTF_SEL, intf_sel);

	mdp4_crtc_setup_blt(crtc);
	if (mdp4_crtc->cmd_mode) {
		unsigned long flags;

		spin_lock_irqsave(&mdp4_crtc->frame_lock, flags);
		mdp4_crtc->streaming = true;
		spin_unlock_irqrestore(&mdp4_crtc->frame_lock, flags);
	}
	mdp4_crtc_kick_cmd(crtc);
}

void mdp4_crtc_wait_for_commit_done(struct drm_crtc *crtc)
{
	/* wait_for_flush_done is the only case for now.
	 * Later we will have command mode CRTC to wait for
	 * other event.
	 */
	mdp4_crtc_wait_for_flush_done(crtc);
}

static const char *dma_names[] = {
		"DMA_P", "DMA_S", "DMA_E",
};

static void mdp4_crtc_flip_cleanup(struct drm_device *dev, void *ptr)
{
	struct mdp4_crtc *mdp4_crtc = ptr;

	drm_flip_work_cleanup(&mdp4_crtc->unref_cursor_work);
}

/* initialize crtc */
struct drm_crtc *mdp4_crtc_init(struct drm_device *dev,
		struct drm_plane *plane, int ovlp_id,
		enum mdp4_dma dma_id)
{
	struct drm_crtc *crtc = NULL;
	struct mdp4_crtc *mdp4_crtc;
	int ret;

	mdp4_crtc = drmm_crtc_alloc_with_planes(dev, struct mdp4_crtc, base,
						plane, NULL,
						&mdp4_crtc_funcs, NULL);
	if (IS_ERR(mdp4_crtc))
		return ERR_CAST(mdp4_crtc);

	crtc = &mdp4_crtc->base;

	mdp4_crtc->ovlp = ovlp_id;
	mdp4_crtc->dma = dma_id;

	mdp4_crtc->vblank.irqmask = dma2irq(mdp4_crtc->dma);
	mdp4_crtc->vblank.irq = mdp4_crtc_vblank_irq;

	mdp4_crtc->err.irqmask = dma2err(mdp4_crtc->dma);
	mdp4_crtc->err.irq = mdp4_crtc_err_irq;

	mdp4_crtc->overlay_done.irqmask = MDP4_IRQ_OVERLAY0_DONE;
	mdp4_crtc->overlay_done.irq = mdp4_crtc_overlay_done_irq;

	snprintf(mdp4_crtc->name, sizeof(mdp4_crtc->name), "%s:%d",
			dma_names[dma_id], ovlp_id);

	spin_lock_init(&mdp4_crtc->cursor.lock);
	spin_lock_init(&mdp4_crtc->frame_lock);
	INIT_DELAYED_WORK(&mdp4_crtc->refresh_work, mdp4_crtc_refresh_work);

	drm_flip_work_init(&mdp4_crtc->unref_cursor_work,
			"unref cursor", unref_cursor_worker);
	ret = drmm_add_action_or_reset(dev, mdp4_crtc_flip_cleanup, mdp4_crtc);
	if (ret)
		return ERR_PTR(ret);

	drm_crtc_helper_add(crtc, &mdp4_crtc_helper_funcs);

	return crtc;
}

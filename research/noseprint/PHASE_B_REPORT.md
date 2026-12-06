# Phase B report: trained nose-print matchers versus the 2022 challenge recipe

Internal research under [#236](https://github.com/namma-indies/app/issues/236),
sub-issue [#249](https://github.com/namma-indies/app/issues/249), on the Phase A
split ([#247](https://github.com/namma-indies/app/issues/247), PR #248). Aggregate
numbers only; no photograph, crop, feature or weight is included or shipped.
The challenge data licence is unconfirmed and the data was used for this internal
evaluation only.

RESULTS_PLACEHOLDER

## Protocol

- **Dogs.** The Phase A seed-236 split: 3,000 calibration and 3,000 held-out
  dogs. Phase B rebuilt it and checked the held-out cohort digest, the dataset
  digest and the held-out pair list (13,111 genuine, 65,555 random impostor
  pairs, 1,097 genuine pairs flagged near-duplicate) against the Phase A report.
- **Train / validation.** The 3,000 calibration dogs were split once more,
  deterministically and dog-disjoint, into 2,400 train dogs (7,803 photos) and
  600 validation dogs (2,635 genuine and 13,175 impostor pairs, 219 genuine
  pairs near-duplicate). Every model choice, epoch and fusion weight was chosen
  on validation pairs, by lowest FNMR at FMR 1e-3 with near-duplicate genuine
  pairs excluded, then FNMR at 1e-2, then AUC. Frozen thresholds were calibrated
  on validation impostors, never on train dogs.
- **Held-out.** Scored once, for the two frozen methods, behind the code guard.
  Metrics and 95% dog-cluster bootstrap intervals (300 replicates) are the Phase
  A ones. Both the main view (random impostors) and the secondary hard-impostor
  view are reported, each with and without near-duplicate genuine pairs.
- **Hard-impostor view.** For each held-out genuine pair, the five most similar
  other-dog held-out images under the frozen Phase A DINOv2-S ONNX cosine
  (Phase A preprocessing), skipping pairs already used, so the ratio stays 5:1.
  That reference favours the ResNeSt recipe if anything, since our methods
  share DINOv2 ancestry.

## Fairness caveats

- The 2022 numbers (86.7% AUC for the arXiv 2205.15934 ensemble, about 89% for
  the best teams, 91.7% for one model on round A) are on official hard pairs
  whose labels are not public. Our main view uses random impostors, which is
  easier, so none of our AUCs is directly comparable with those. The only fair
  comparison is our method against the paper recipe on our own held-out pairs,
  trained on the same dogs and selected on the same validation dogs.
- Everything here was trained and scored on challenge crops of median 224 px.

## What was tried

### Stage 1: cheap candidates (validation pairs only)

Selection metric: FNMR at FMR 1e-3 with near-duplicate genuine pairs excluded
(2,416 genuine, 13,175 impostor validation pairs). For scale, the Phase A
frozen DINOv2-S centre-crop baseline had 69.5% on held-out dogs.

| Frozen features (validation, near-duplicates excluded) | pooling | whitening dims | AUC | FNMR@1e-2 | FNMR@1e-3 |
|---|---|---|---|---|---|
| DINOv2-S | cls | none | 0.920 | 46.9% | 65.1% |
| DINOv2-S | cls | 256 | 0.945 | 28.9% | 40.9% |
| DINOv2-S | mean | 256 | 0.944 | 27.2% | 40.1% |
| DINOv2-S-reg4 | mean | 256 | 0.955 | 25.7% | 41.6% |
| DINOv2-B | cls | none | 0.959 | 38.1% | 57.6% |
| DINOv2-B | mean | 256 | 0.965 | 22.4% | 33.8% |
| DINOv2-B | gem | 256 | 0.965 | 23.0% | 34.1% |
| DINOv2-B-reg4 | gem | 256 | 0.962 | 22.5% | 36.5% |
| DINOv2-L | cls | none | 0.977 | 29.5% | 54.9% |
| DINOv2-L | mean | 512 | 0.980 | 16.1% | 32.3% |
| DINOv2-L | gem | 512 | 0.979 | 15.9% | 31.9% |
| CLIP-B/16 | mean | 256 | 0.926 | 33.3% | 46.4% |
| ConvNeXt-B | cls | 256 | 0.948 | 29.1% | 49.0% |
| DINOv2-S@224:full:gray | mean | 256 | 0.931 | 35.2% | 48.0% |
| DINOv2-S@224:full:clahe | mean | 256 | 0.941 | 29.0% | 43.4% |
| DINOv2-S@224:full:gray_clahe | mean | 256 | 0.922 | 37.6% | 50.2% |
| DINOv2-S@336:full:rgb | mean | 256 | 0.941 | 29.1% | 44.8% |
| DINOv2-S + DINOv2-S flip | gem | 256 | 0.944 | 27.0% | 39.5% |
| DINOv2-B + DINOv2-B flip | mean | 256 | 0.967 | 21.6% | 32.9% |

Findings. Full-crop resize beats Phase A's centre crop (the crop edge carries
texture). PCA whitening fitted on train-dog features is the single cheapest
win (DINOv2-S 65% to 41%). Mean-patch or GeM pooling beats the CLS token once
whitened. Backbone size matters most: S 40%, B 34%, L 32%. CLIP-B/16 and
ConvNeXt-B are clearly worse than any DINOv2. Grayscale and CLAHE hurt
(DINOv2 expects RGB), 336 px input adds nothing on 224 px crops, and flip TTA
gains at most one point. Register (reg4) variants are no better.

| Metric head on cached features | head | AUC | FNMR@1e-2 | FNMR@1e-3 |
|---|---|---|---|---|
| DINOv2-S cls | sub-center ArcFace (3), 256-d, best epoch 18 | 0.954 | 26.9% | 36.9% |
| DINOv2-B cls | sub-center ArcFace (3), 256-d, best epoch 9 | 0.966 | 22.0% | 36.1% |
| DINOv2-B mean | sub-center ArcFace (3), 256-d, best epoch 14 | 0.969 | 21.2% | 32.0% |
| DINOv2-L mean | sub-center ArcFace (3), 256-d, best epoch 9 | 0.979 | 16.3% | 29.9% |
| DINOv2-L GeM | sub-center ArcFace (3), 256-d, best epoch 5 | 0.982 | 15.1% | 29.0% |

| SIFT fusion (DINOv2-B mean + head) | AUC | FNMR@1e-2 | FNMR@1e-3 |
|---|---|---|---|
| DINOv2-B mean + head, cosine only | 0.969 | 21.2% | 32.0% |
| SIFT/RANSAC only | 0.617 | 76.7% | 76.7% |
| logistic fusion, dog-disjoint two-fold | 0.970 | 20.8% | 31.5% |

SIFT adds half a point: on 224 px crops the RANSAC score is zero for most
pairs. Fusion is dropped from the frozen method.

STAGE2_PLACEHOLDER

## Head-to-head: the paper recipe

The 3rd-place solution ([arXiv 2205.15934](https://arxiv.org/abs/2205.15934),
[muzishen/Pet-ReID-IMAG](https://github.com/muzishen/Pet-ReID-IMAG), Apache-2.0,
built on fast-reid) trains ResNeSt-101 with IBN and non-local blocks, GeM
pooling, a BN neck, cosine softmax (s=64, m=0.35) plus pair-wise circle loss
plus batch-hard triplet plus label-smoothed cross-entropy, Adam at 3.5e-4 with
warm-up and a frozen backbone for the first iterations, 35 epochs, batches of
20 identities x 4 photos, and heavy augmentation (random resized crop, flip,
padding and crop, colour jitter, affine, AugMix, AutoAugment, Gaussian blur),
separately at 224, 256 and 288, then fuses the three models. No code was
copied and no released weights were used; `train.py` re-implements the recipe
from the published configs.

**Reduced run here (this Mac, MPS).** ResNeSt-50 at 224 only, 35 epochs, same
losses, optimiser, sampler and augmentation. Deviations, all recorded in the
run config: depth 50 instead of 101; no IBN or non-local blocks (not in timm);
single scale; no mixed precision; warm-up and freeze iteration counts scaled
to the 2.5x smaller train set.

**GPU ask for the full recipe (not run; needs an explicit go from Aswin).**
ResNeSt-101 at 224, 256 and 288 on this Mac would take about 11.5 h
(2.9 h + 3.8 h + 4.8 h at the measured 26 img/s train step). The authors report
about 1.5 h per scale on one V100 16 GB. Needed: one CUDA GPU with at least 16 GB
(V100, A10, A100 or L4 class), about 5 h sequential or 1.5 h on three GPUs, a
CUDA PyTorch 2.15 and timm environment, the 1.8 GB crop set copied to the box,
and the `finetune --recipe paper --backbone resnest101e.in1k --size {224,256,288}`
runs; weights never leave the box. IBN and non-local blocks would also have to
be added to the backbone for a faithful run.

## What this suggests for clinic photos

CLINIC_PLACEHOLDER

## Licences

Every model and package is listed in [LICENSES.md](LICENSES.md). Backbones used
or evaluated: DINOv2 S/B/L and the reg4 variants (Apache-2.0), OpenAI CLIP
ViT-B/16 (MIT), ConvNeXt-B (Apache-2.0 timm weights), ResNeSt-50/101 ImageNet
weights (Apache-2.0). Training code is plain PyTorch under the repository MIT
licence. Nothing non-permissive (DINOv3, MegaDescriptor, MiewID, challenge
weights) was used.

## Validation and reproducibility

VALIDATION_PLACEHOLDER

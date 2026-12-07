# Phase B report: trained nose-print matchers versus the 2022 challenge recipe

Internal research under [#236](https://github.com/namma-indies/app/issues/236),
sub-issue [#249](https://github.com/namma-indies/app/issues/249), on the Phase A
split ([#247](https://github.com/namma-indies/app/issues/247), PR #248). Aggregate
numbers only; no photograph, crop, feature or weight is included or shipped.
The challenge data licence is unconfirmed and the data was used for this internal
evaluation only.

## Results

**Headline.** On the fair comparison (same 2,400 train dogs, same 600
validation dogs for every choice, same 3,000 held-out dogs scored once), our
method beats the reduced 2022 recipe on the tail at both operating points, and
the intervals do not overlap. Our method is a DINOv2-S fine-tune (22M
parameters, 224 px, single scale, no test-time augmentation); the paper recipe
here is ResNeSt-50 at 224 px with flip averaging, trained with a circle term
that differs from the paper's (see the head-to-head section). Near-duplicate
genuine pairs excluded, main view:

| Held-out, random impostors, near-duplicates excluded | AUC | FNMR@1e-2 | FNMR@1e-3 |
|---|---|---|---|
| Ours: DINOv2-S fine-tune | 0.982 [0.980, 0.984] | 16.4% [15.1, 17.7] | **29.6% [26.6, 32.5]** |
| Paper recipe, reduced: ResNeSt-50 + flip | **0.985 [0.983, 0.986]** | 20.4% [18.7, 22.0] | 37.4% [34.7, 40.2] |
| Phase A baseline: frozen DINOv2-S, centre crop | 0.883 | 53.6% | 69.5% |

The paper recipe has a slightly higher AUC (its intervals overlap ours) but a
worse tail at both targets. Those two facts go together: the ResNeSt
embedding separates typical pairs a little better and the hardest genuine
pairs worse, and for verification the tail is what matters.

**Whether this beats the 2022 entries.** Not answerable on this data, and the
report does not claim it. The published 86.7–91.7% AUCs are on the official
hard pairs, whose labels are not released, so no number here is comparable
with them. What is established: on our held-out pairs, trained and selected
identically, our method beats a reduced reproduction of the 3rd-place recipe
(ResNeSt-50, single scale, no IBN or non-local blocks, a globally pooled
circle loss at margin 0.25 instead of the per-anchor loss at 0.35). The full recipe
(ResNeSt-101, three scales, fused) was not run; the GPU ask below is what it
would take, and the reduced run's validation curve was still improving at the
end, so the full recipe could close some of the gap.

**All genuine pairs (near-duplicates included), main view.**

| Held-out, random impostors, all genuine pairs | AUC | FNMR@1e-2 | FNMR@1e-3 |
|---|---|---|---|
| Ours: DINOv2-S fine-tune | 0.984 [0.982, 0.985] | 15.0% [13.9, 16.2] | 27.2% [24.4, 29.8] |
| Paper recipe, reduced: ResNeSt-50 + flip | 0.986 [0.984, 0.987] | 18.7% [17.0, 20.3] | 34.3% [31.8, 36.9] |

Including the 1,097 near-duplicate genuine pairs lowers every FNMR by one to
three points on the main view, the same direction and size as in Phase A. The ordering does
not change.

**Hard-impostor view (secondary).** Same genuine pairs; impostors are the five
most similar other-dog images under the frozen Phase A DINOv2-S score.

| Held-out, hard impostors, near-duplicates excluded | AUC | FNMR@1e-2 | FNMR@1e-3 |
|---|---|---|---|
| Ours: DINOv2-S fine-tune | 0.851 [0.840, 0.860] | 44.7% [42.9, 46.7] | 55.0% [51.9, 59.0] |
| Paper recipe, reduced: ResNeSt-50 + flip | 0.846 [0.837, 0.854] | 53.1% [50.9, 55.1] | 63.9% [61.3, 66.0] |

| Held-out, hard impostors, all genuine pairs | AUC | FNMR@1e-2 | FNMR@1e-3 |
|---|---|---|---|
| Ours: DINOv2-S fine-tune | 0.864 [0.854, 0.872] | 41.0% [39.3, 42.8] | 50.5% [47.6, 54.1] |
| Paper recipe, reduced: ResNeSt-50 + flip | 0.859 [0.850, 0.867] | 48.7% [46.6, 50.6] | 58.6% [56.2, 60.6] |

Against look-alike dogs both methods lose roughly half the genuine pairs at
FMR 1e-3. Ours still leads at both targets with non-overlapping intervals,
even though the impostors were chosen with a DINOv2-S score, which should
favour the ResNeSt recipe if anything. This view is closer in spirit to the
official challenge pairs than the main view, and it says the problem is far
from solved at 224 px.

**Frozen thresholds.** Thresholds were set on validation impostors and
applied once. On held-out random impostors they transferred: ours gave FMR
1.06% [0.79, 1.40] with FNMR 16.1% at the 1e-2 threshold, and FMR 0.13%
[0.01, 0.22] with FNMR 27.7% [25.4, 40.6] at the 1e-3 threshold; the paper
recipe gave 1.06% with 19.9%, and 0.08% with 38.8%. The same thresholds on
hard impostors give FMR 38.6% and 13.2% (ours) and 31.6% and 6.8% (paper):
a threshold calibrated on random dogs is meaningless against look-alikes, so
any clinic threshold must be calibrated on a hard pool.

**Stage 3 candidates and selection.** All candidates were frozen into hashed
method files and scored on validation only; the frozen rule picked one per
side before the single held-out run.

| Candidate (validation, near-duplicates excluded) | AUC | FNMR@1e-2 | FNMR@1e-3 |
|---|---|---|---|
| DINOv2-S fine-tune (selected as ours) | 0.979 | 15.8% | **26.6%** |
| DINOv2-S fine-tune + flip | 0.980 | 15.7% | 27.6% |
| DINOv2-B fine-tune | 0.987 | 13.5% | 26.9% |
| DINOv2-B fine-tune + flip | 0.987 | 13.3% | 27.3% |
| DINOv2-L frozen, GeM, whitening + ArcFace head | 0.982 | 15.1% | 29.0% |
| ResNeSt-50 paper recipe + flip (selected as paper) | 0.987 | 18.3% | **37.6%** |
| ResNeSt-50 paper recipe | 0.986 | 19.4% | 37.8% |

Decision to flag: the rule chose DINOv2-S over DINOv2-B by 0.3 points at
FMR 1e-3 (about seven validation pairs), although B had a clearly better AUC
and FNMR at 1e-2. The rule was frozen before Stage 3 and was applied as
written. DINOv2-B is four times slower to train and its held-out numbers are
unknown; if a second held-out run is ever authorised, B is the one to score,
and the lock will record the reason.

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

| SIFT fusion (DINOv2-B mean + head) | pairs | AUC | FNMR@1e-2 | FNMR@1e-3 |
|---|---|---|---|---|
| DINOv2-B mean + head, cosine only | all 2,416 / 13,175 | 0.969 | 21.2% | 32.0% |
| SIFT/RANSAC only | all | 0.617 | 76.7% | 76.7% |
| cosine only, within-fold pairs | 2,416 / 6,639 | 0.969 | 21.4% | 33.4% |
| logistic fusion, dog-disjoint two-fold, within-fold pairs | 2,416 / 6,639 | 0.969 | 20.9% | 32.6% |

The two folds are dog-disjoint halves of the validation dogs; a pair counts
for a fold only when both of its dogs are in it, so the 6,536 impostor pairs
that straddle the halves are left out of fitting and evaluation (an earlier
version assigned pairs by their first dog only; review caught it and the
table was re-run). SIFT adds under a point: on 224 px crops the RANSAC score
is zero for most pairs. Fusion is dropped from the frozen method.

### Stage 2: fine-tunes and the reduced head-to-head (validation pairs only)

| Trained on 2,400 train dogs | best epoch | AUC | FNMR@1e-2 | FNMR@1e-3 | train img/s (backbone unfrozen) |
|---|---|---|---|---|---|
| DINOv2-S fine-tune, ArcFace (s=32, m=0.3), 24 x 2 batches, 15 epochs | 14 / 15 | 0.979 | 15.7% | 26.6% | 17–43 |
| DINOv2-B fine-tune, same recipe, gradient checkpointing, 15 epochs | 15 / 15 | 0.987 | 13.5% | 26.9% | 4–10 |
| Paper recipe, reduced: ResNeSt-50 @224, 35 epochs | 32 / 35 | 0.986 | 19.4% | 37.8% | 34–36 |

Fine-tuning is where the gain is: DINOv2-S goes from 40% (frozen, whitened) to
26.6%, and from 65% for the Phase A-style raw CLS. DINOv2-B ends at a similar
FNMR with a higher AUC. The reduced paper recipe reaches a comparable AUC
(0.986) but a much worse tail: 37.8% at FMR 1e-3. ResNeSt's validation curve
was still falling at epoch 32 of 35; more epochs or the full 101-depth,
three-scale version could narrow the gap, and that is exactly what the GPU
ask below would settle.

Two training incidents are worth recording because they changed the recipe.
First, with 12 identities x 4 photos per batch, an ArcFace classifier
initialised at random did not converge on these features (the loss rose over
400 iterations) while random batches converged; 24 x 2 batches converge, so
the DINOv2 recipe uses those, and the backbone stays frozen for the first 300
iterations so it cannot drift under a classifier that has not learned yet.
Second, the paper's own settings (CosFace s=64, m=0.35, Adam 3.5e-4, 16 x 4)
converge, just slowly, so the paper recipe was left as configured.

Laptop notes. Throughput was measured again under load: sustained training
ran at 17–43 img/s for DINOv2-S and 33–36 img/s for ResNeSt-50, against 47
and 44 img/s in the cold probe; the limiting factor was 16 GB unified memory
(the GPU holds 8–13 GB wired during training), not heat. DINOv2-B at batch 48
swapped to 4 img/s and was resumed with activation checkpointing at 9.5 img/s.
Every run checkpoints each epoch and resumes from `last.pt`; one resume was
exercised after the harness stopped the chain at a time limit, one after the
checkpointing change. No battery pause triggered.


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
optimiser, sampler and augmentation, and the same losses with one exception
found in review (below). Deviations, all recorded in the
run config: depth 50 instead of 101; no IBN or non-local blocks (not in timm);
single scale; no mixed precision; warm-up and freeze iteration counts scaled
to the 2.5x smaller train set.

**Circle-loss discrepancy, found in review after the held-out run.** The
ResNeSt run scored above used a pair-wise circle loss that pooled every
positive and negative pair of the batch into one log-sum-exp, with margin
0.25, where the reference reduces per anchor and the paper config uses margin
0.35 (gamma 64 in both). The code now matches the reference, with a test
against a per-anchor reimplementation, and the paper recipe records the
margin and gamma in its config. The comparator was not re-trained: that is
about 3 h on this Mac plus a second held-out run, which the guard refuses
without an explicit go and a logged reason. Until then the head-to-head is
against a reduced recipe whose circle term differs from the paper's, on top
of the depth, scale and block reductions above.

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

Everything above is on crops of median 224 px, which is the wrong regime for
clinic photos, so the transferable lessons are about method, not numbers.

- **The gains came from identity training, not from texture.** At 224 px the
  ridge and bead pattern that makes a nose print a print is barely resolved:
  SIFT with RANSAC scored zero on most pairs, and 336 px input added nothing
  because there was nothing more to resolve. The fine-tune learned coarse
  nostril shape, philtrum and pigment layout. A clinic photo at 10–20x the
  pixel density carries the actual print, and none of the methods here is set
  up to use it: DINOv2 at 224 would throw it away on resize. The next build
  should feed the print at native scale (tiles or 518 px DINOv2 input) and
  re-test keypoint matching, which should stop being a no-op.
- **Hard impostors are the clinic case.** In a clinic every photo is taken
  the same way, so condition cues that separate random dogs here vanish and
  the hard-impostor view is the honest one. On it both methods lose half the
  genuine pairs at FMR 1e-3, and a threshold set on random impostors passes
  13–39% of look-alikes. Any clinic threshold has to be calibrated on
  look-alike pairs, and the bench already supports that view.
- **Expect the fine-tune lesson to transfer, the weights not to.** Fine-tuning
  a self-supervised ViT on a few thousand identities beat both the frozen
  features and the ReID recipe on the tail. That is the recipe to repeat on
  clinic data. The weights trained here cannot be used (licence) and should
  not be: they are tuned to low-resolution challenge crops.
- **What a usable number looks like.** A verify step a vet can trust needs
  FNMR in the low single digits at FMR 1e-3 on look-alike impostors, roughly
  ten times better than the 30% (random) and 55% (hard) here. That gap will
  not close on this data; it needs a few hundred clinic dogs with two or more
  sessions each, which is the Phase A fixed-enrolment protocol with real
  captures. Until then nothing from this research goes near the app.

### Reference pair smoke check (one dog, two phone close-ups)

Aswin's two reference photos (same dog, same session, 5712 x 4284 px, the
Phase A reviewed nose boxes, both passing the Phase A capture gates) were
scored with the frozen methods by the `verify` command: no retraining, no
reselection, no held-out scoring, lock untouched. The reviewed crops are
1340 x 1140 and 1250 x 1180 px, about 5.6–6x the 224 px model input, and were
downscaled with area interpolation like every training crop larger than 224.

| Method | pair score | FMR 1e-2 threshold | FMR 1e-3 threshold | best of 11,515 distractors | rank of true partner |
|---|---|---|---|---|---|
| Ours: DINOv2-S fine-tune | 0.834 | 0.279, pass | 0.376, pass | 0.438 | 1 / 1 |
| DINOv2-B fine-tune | 0.860 | 0.262, pass | 0.382, pass | 0.504 | 1 / 1 |
| Paper recipe, reduced: ResNeSt-50 + flip | 0.832 | 0.361, pass | 0.476, pass | 0.464 | 1 / 1 |
| Frozen DINOv2-S, CLS, full-crop resize | 0.925 | 0.834, pass | 0.882, pass | 0.875 | 1 / 1 |

Thresholds are the validation-calibrated ones (validation FMR 0.99% and
0.10%). The 1:N gallery is every photo of the 600 validation and 3,000
held-out dogs (11,515 photos, none trained on); each photo, used as the probe,
ranks its partner first in both directions. For the fine-tunes no validation
impostor pair scores as high as this pair, and the margin over the best
distractor is roughly twice the FMR 1e-3 threshold; for the frozen baseline
the margin is 0.05 on a threshold of 0.88, a far thinner pass (Phase A's own
ONNX centre-crop score for the pair was 0.944, uncalibrated).

Caveats, which outweigh the pass: one dog and one same-session pair, which
is the easiest possible genuine pair (same lighting, same distance, minutes
apart); phone close-ups are a different domain from the detector crops the
thresholds were calibrated on, so the thresholds are not known to hold for
clinic photos and the distractors are easier than clinic look-alikes would
be; and 5.6x downscaling discards the print texture, so this is a check that
the pipeline runs on real captures, not evidence of clinic accuracy.

## Licences

Every model and package is listed in [LICENSES.md](LICENSES.md). Backbones used
or evaluated: DINOv2 S/B/L and the reg4 variants (Apache-2.0), OpenAI CLIP
ViT-B/16 (MIT), ConvNeXt-B (Apache-2.0 timm weights), ResNeSt-50/101 ImageNet
weights (Apache-2.0). Training code is plain PyTorch under the repository MIT
licence. Nothing non-permissive (DINOv3, MegaDescriptor, MiewID, challenge
weights) was used.

## Validation and reproducibility

- **Tests.** 21 Phase B synthetic tests (tiny untrained `resnet10t`, 60
  generated dogs, no downloads) plus the 56 Phase A tests run in the
  `noseprint` CI job on CPU-only torch; the Phase B set covers the protocol
  split and digests, the feature cache, whitening and scoring, every head and
  loss, the spec parser, fine-tune resume, freeze, the hard-impostor view and
  the held-out guard end to end.
- **Frozen artefacts (all in `~/.cache/noseprint`, none committed).** Protocol
  `22f22207…`, with the Phase A held-out cohort digest and pair list verified.
  Hard-impostor trials `e3526de3…`, built from Phase A DINOv2-S ONNX features
  `4df36ef0…`. Method files: ours `bbd22029…` (method digest `2e9273a3…`,
  checkpoint `a64fbf03…`), paper `98c0b15f…` (method digest `111ebcc5…`,
  checkpoint `d53715ea…`). Each method file records the backbone, size,
  preprocessing, TTA, pooling, checkpoint path and SHA-256, and licence.
- **One held-out run.** The lock in `runs/heldout-lock.json` records a single
  run at 2026-12-07 01:00:12 UTC (06:30 IST) with the two method digests
  above; `heldout` refuses to run again without `--override-guard` and a
  logged reason. The results file `results/heldout.json` carries the protocol
  and hard-view digests, every operating point, interval and threshold.
- **Data and weights.** Crops, features (`.npz`), checkpoints (`.pt`) and the
  ONNX reference are gitignored and live only in the cache; the repository
  holds code, tests and this aggregate report.
- **Reproducing.** The commands are in the README's Phase B section; a
  repeat from the same cache and checkpoints reproduces the validation tables
  exactly and the held-out tables up to bootstrap sampling.

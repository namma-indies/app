# Dog nose-print research bench — Phase A

Research tooling for [#247](https://github.com/namma-indies/app/issues/247), under
[#236](https://github.com/namma-indies/app/issues/236). This measures whether
close-up nose texture is useful. It does not establish that a dog is identified.
No app import, API, database, vendor upload, training, or production connection
is involved. `build-foundations.md` §9 is unchanged.

## What a good capture looks like

Only trained clinic/vaccination staff photograph a dog already being handled.
No extra restraint or sedation for this experiment; the vet can stop at any
time. Never ask someone to approach a street dog for a nose photograph.

- Use the main camera at roughly **15–30 cm**, moving back if the phone cannot
  focus that close. Distance is a starting point, not a validated capture rule.
  Avoid digital zoom, portrait blur, filters and screenshots.
- Aim near straight on, with both nostrils and the complete textured nose pad
  visible. The reference setup is a nose filling about a quarter of the frame,
  sharp ridge texture, daylight and a head gently steadied by an existing
  handler's hand under the chin. Keep that hand outside the nose crop. Frame
  as tightly as practical to avoid people; no reference photographs are included.
- Tap to focus **on the nose**, not the eyes. Inspect at full resolution. A sharp
  eye and soft nose is a failed frame. Aim for **at least 400×240 native pixels**
  in the nose box; enlargement does not create ridge detail.
- Use diffuse daylight or soft continuous light. Avoid direct flash, strong
  point lights, deep shadow and a large white reflection on a wet nose.
- If dirt, discharge, fingers or equipment obscure the nose, label it occluded.
  Any cleaning follows the clinic's normal care and the vet's direction.
- Take **3–5 original frames per session**, with slight angle changes. Keep the
  failures as well as successes. Stop within **60 seconds**; record failed
  attempts even if no frame was saved. A burst is one session.
- Repeat in **two sessions on different days**. Label the dog independently of
  these matchers, using the clinic's ground truth. A few seconds apart with the
  same background is an easy smoke test; it cannot answer cross-day accuracy.

## Photos needed for a real answer

Start with approximately **200 independently identified adult dogs (at least
six months old) × two different-day sessions × 3–5 frames**: **1,200–2,000
original photographs**, including failed frames. Have at least **50 dogs with
an awake follow-up**. If the two sessions do not provide that, collect one
additional awake session for those dogs (another 150–250 frames). Never add
sedation for photography. Use 2–3 typical staff phones; include dark, pink,
scarred and dirty noses and the lighting actually encountered. Record condition,
phone, light, time spent and failed attempts. Keep puppies in a separate dataset.

For the immediate reference dog, the next useful data is **3–5 new frames on
another day**, plus **other independently identified dogs photographed the same
way on two days**. Include similar-looking noses, not just easy different breeds.
One genuine pair supplies no impostor/FMR evidence.

The default 50/50 split leaves about 100 dogs in each cohort. Two sessions per
dog give 100 genuine session comparisons in each cohort, and 4,950 distinct
impostor dog pairs. Multiple comparisons sharing a dog are correlated: they are
not thousands of independent dogs. This is a feasibility cohort, not proof of
a production FMR of 1e-3, and not a 1:N identification study. Agree the data
permission, independent identity labels, retention and deletion before collection.
Do not record locations, people or clinical identifiers in folder names.

## Separate environment

Python **3.12** is the tested version. From the repository root:

```sh
cd research/noseprint
python3.12 -m venv /tmp/noseprint-env
/tmp/noseprint-env/bin/python -m pip install -r requirements-test.txt
# Only for the global baseline:
/tmp/noseprint-env/bin/python -m pip install -r requirements-dinov2.txt
```

Use this interpreter in the commands below. Do not install these requirements
into the backend/frontend environments. No PyTorch, Transformers, hub execution,
or weight download is used by the bench. SIFT works entirely offline.

### Optional DINOv2 weights

The accepted model is the **Apache-2.0 DINOv2-small/vits14** ONNX export from
[sefaburak/dinov2-small-onnx](https://huggingface.co/sefaburak/dinov2-small-onnx),
revision `7a5e61628117b5a8bd6f5e2b2385b76da1b4582e`. Its model card explicitly
declares Apache-2.0; the [original Meta model card](https://github.com/facebookresearch/dinov2/blob/main/MODEL_CARD.md)
also licenses the model Apache-2.0. No nose-specific head or challenge weights.

Download explicitly, outside the checkout, if desired:

```sh
curl --fail --location --output /tmp/dinov2_vits14.onnx \
  https://huggingface.co/sefaburak/dinov2-small-onnx/resolve/7a5e61628117b5a8bd6f5e2b2385b76da1b4582e/dinov2_vits14.onnx
shasum -a 256 /tmp/dinov2_vits14.onnx
```

Expected SHA-256:
`4df36ef0716a8f17d984fc7546a3a5d670fda6911eb298592250cb9e26756063`.
The bench refuses a different file. The file is about 87 MB and is never
downloaded automatically or by CI. Preserve upstream notices if redistributing
models or environments; this repository redistributes neither.

## Localization and capture quality

**Phase A uses human bounding boxes, not an automatic nose detector.** No
licensed detector validated for these noses was established by the feasibility
study. Human localization isolates the matching question before paying for
detector training, and works with pink/scarred noses without a dark-colour
heuristic. A reviewer draws a tight box around the entire nose pad including
nostrils, excludes chin/hand where possible, confirms it is a nose, and separately
marks `clear`, `occluded` or `unknown`. Review without looking at match scores.

Occlusion here is a **required human check**, not an inferred property of a sharp
or dark patch. Missing review fails closed. Dirt, partial framing, fingers or
discharge hiding texture count as occlusion. A box cannot automatically validate
anatomy. An automatic capture detector is a later experiment with its own labels
and licence review.

Automatic gates use the original oriented crop: width ≥400, height ≥240;
Laplacian variance ≥60 after resizing to width 400; no more than 15% grayscale
pixels ≥250 (glare/clipping) and no more than 60% ≤5 (deep shadow). These are
**uncalibrated starting hypotheses**. Dark/depigmented noses, noise, JPEG edges
and fur can fool pixel heuristics. Freeze thresholds on calibration dogs before
opening the test results. All thresholds, model hashes, source digest and package
versions accompany the report.

Coordinates are integer **`[x, y, width, height]`**, in the full-resolution image
after EXIF orientation, as decoded by OpenCV. No silent box clamping.

```sh
/tmp/noseprint-env/bin/python bench quality ORIGINAL.jpg \
  --box 100 200 600 440 --nose-confirmed --occlusion clear

/tmp/noseprint-env/bin/python bench verify A.jpg B.jpg \
  --box-a 100 200 600 440 --box-b 120 180 620 450 \
  --nose-confirmed --occlusion-a clear --occlusion-b clear \
  --matcher both --weights /tmp/dinov2_vits14.onnx \
  --out /tmp/pair-check.json
```

Use your reviewed boxes, not the illustrative coordinates above. `verify`
reports both checks and scores only if both pass. Scores are **not probabilities
or an identity decision**: neither matcher has a universal match threshold.
`--matcher sift` needs no weights. `match A_CROP.png B_CROP.png` scores already
cropped images without capture gates. `quality --save-crop /tmp/nose.png` is an
explicit private export of a passing crop only; normally no images are written.

## Folder evaluation

Keep captures and annotation/report files **outside the git checkout**:

```text
CAPTURES/
  dog_001/
    2026-01-01/       # one capture session; names sort chronologically
      frame_1.jpg
      frame_2.jpg
    2026-01-03/
      frame_1.jpg
  dog_002/
    ...
```

Dogs must be independently known individuals. Different folders alone cannot
establish a negative label. JPEG, PNG and WebP are supported. Empty session
directories count as failed capture, and attempts with no folder can be declared
in the annotation file. Every attempted session must be represented, including
timeouts. Otherwise failure-to-capture (FTC) is underestimated.

Create a private annotation JSON file (only a small illustrative excerpt):

```json
{
  "schema_version": 1,
  "sessions": {
    "dog_001/2026-01-01": {
      "condition": "sedated", "phone_model": "phone-a",
      "lighting": "diffuse daylight", "capture_seconds": 18
    },
    "dog_001/2026-01-03": {"condition": "awake", "capture_seconds": 60}
  },
  "frames": {
    "dog_001/2026-01-01/frame_1.jpg": {
      "bbox_xywh": [100, 200, 600, 440],
      "nose_confirmed": true, "occlusion": "clear"
    }
  }
}
```

Unannotated images still count as attempted frames and fail with
`missing_annotation`; stale paths are errors. Conditions are `awake`, `sedated`
or `unknown`. The bench refuses exact duplicate decoded pixels across dogs or
sessions; manually check re-encoded duplicates too. Filenames, rejected-frame
reasons and split IDs in the JSON are private research output.

```sh
/tmp/noseprint-env/bin/python bench evaluate CAPTURES \
  --annotations ANNOTATIONS.json --matcher sift --out /tmp/sift-results.json

/tmp/noseprint-env/bin/python bench evaluate CAPTURES \
  --annotations ANNOTATIONS.json --matcher both \
  --weights /tmp/dinov2_vits14.onnx --frames all --out /tmp/both-results.json
```

`--protocol dog|session|both` defaults to both. Each uses the same deterministic,
seeded **dog-disjoint calibration/test** split. Neither frozen backbone is trained
here. At least four dogs with two sessions each are needed to produce both
classes in each cohort; meaningful low-FMR estimates require much more.

- **`dog_holdout`:** compare session pairs within each cohort; same-dog trials
  always come from different sessions. No test identity calibrates thresholds.
- **`session_holdout`:** each dog's first session is enrollment; only later
  sessions are probes, each compared to the cohort's enrolled dogs. Probe frames
  never enter enrollment. Calibration still uses separate dogs. Two sessions
  suffice. A failed enrollment stays failed; a later good session cannot replace
  it. Probe-condition slices reuse the calibration thresholds.

The `best` policy picks the sharpest accepted frame per session without matcher
scores or labels. `all` takes the maximum across accepted frame-pair scores;
calibrate this policy separately because more chances also increase impostor
scores. Features are extracted once per selected frame. Large all-frame cohorts
can need substantial RAM/time. `--max-pairs` bounds each partition/protocol and
fails rather than quietly sampling; it can be raised explicitly.

The JSON reports:

- **ROC AUC**, and **FNMR at empirical FMR ≤1e-3 and ≤1e-2**, with ties kept
  together and no interpolation through a false-match jump. Test ROC points are
  descriptive and labelled as choosing a threshold on test labels.
- **Frozen calibration thresholds**, their calibration rates, achieved test FMR
  and FNMR, and whether test FMR actually met the target. A calibration target
  does not guarantee the same test FMR.
- Impostor/genuine comparison counts, distinct impostor dog pairs and warnings
  when FMR resolution is too coarse. No independent-trial confidence claim is
  made from correlated pairs. An inadequate cohort reports `insufficient_pairs`
  and null metrics instead of an accuracy number.
- **Session FTC:** sessions with zero accepted frames / all attempted sessions,
  including empty attempts; and the separate **frame rejection rate**. Every
  rejected frame carries all measurable reasons. Capture counts are also split
  by cohort and awake/sedated/unknown condition.
- Potential versus scored pairs: recognition metrics condition on successful
  capture, so read FTC alongside them. Many failed sessions can make conditional
  accuracy look good while the experiment fails practically.

Outputs named with `--out` and explicit crop exports use mode 0600 and refuse
overwrite/symlinks. Default JSON goes to stdout. No image bytes or embeddings are
included in metrics. Do not publish local reports or reference photos by mistake.

## Matchers and limitations

**SIFT + RANSAC** uses OpenCV SIFT (up to 1,200 features at maximum side 512),
mutual 0.75 Lowe-ratio matches, a RANSAC homography, at least eight inliers and
at least 2% inlier hull coverage in both crops. Score is inlier count divided by
the geometric mean of feature counts. Sparse or degenerate evidence scores zero;
eight matches in a texture-rich nose can still be a small score. The method is
not learned; repeated ridges and nonplanar pose changes can defeat it.

**DINOv2-small** uses RGB, shorter-side resize to 256, centre crop 224, ImageNet
normalization, the exported 384-dimensional global CLS output, L2 normalization
and cosine similarity. OpenCV bicubic is a versioned preprocessing choice, not
claimed bit-identical to PIL. Centre cropping may omit outer texture. A generic
backbone may match shape, colour or remaining context instead of nose ridges;
high cosine on one genuine pair proves no biometric specificity.

Both are baselines. No score links an identity, and the bench does not train a
model or choose a product go/no-go. Cross-day and look-alike impostor data decide
whether further research is warranted.

## Optional challenge-layout reader and identity holdout

The bench can **read** separately supplied CVPR 2022 Pet Biometric Challenge
crops; it includes and downloads none of them. **The Ant Group dataset licence
and challenge-weight licences are unconfirmed.** A competitor's Apache-2.0 code
licence does not license its re-uploaded data. Use requires a separate decision
for an internal evaluation, with no redistribution of data, crops or derived
images and no training of anything that ships. Challenge weights are never used.

The supplied mirror's training layout is `dir_train/identity/photo.jpg`.
`noseprint.challenge.load_pair_list` also reads the validation/test format
`imageA,imageB[,label]`: `1` means same dog, `0` different. Unlabelled rows retain
`None`; predictions are never interpreted as ground truth. The supplied test
list has no labels, and no validation set is assumed or reconstructed. The
command below evaluates the **training identities only**, with frozen matchers:

```sh
/tmp/noseprint-env/bin/python bench challenge PRIVATE_DATA/dir_train \
  --matcher both --weights /tmp/dinov2_vits14.onnx \
  --seed 236 --impostor-ratio 5 --near-duplicate-bits 6 \
  --bootstrap 300 --workers 4 --work-dir PRIVATE_DATA \
  --out /tmp/challenge-holdout.json
```

`PRIVATE_DATA` and scratch data must be outside the checkout. No downloaded
script, notebook, pickle, archive hook or executable is loaded or run. The bench
accepts extracted image files and CSV text, not archives. Before obtaining data,
check free space and archive expansion and keep data plus scratch below 20 GB.
The command enforces a 20 GB total budget for its work directory; private numeric
feature scratch files are removed on exit and are not images or exported models.
Four extraction workers cap concurrency, and a bounded feature cache limits RAM.

All identities are deterministically split 50/50 by a seeded hash. Calibration
and test dogs never overlap. All different-source-photo genuine pairs within
each identity are retained. The adapter excludes a `photo-0.jpg` only when the
same identity also contains `photo.jpg`, treating the two named exports as one
source. Counts are reported. Exact decoded copies across different identities
quarantine those identities rather than relabeling them. Unreadable images and
identities with fewer than two readable originals are counted explicitly.

Impostors are sampled uniformly over distinct dog pairs, then uniformly over
each dog's photographs, without repeated unordered image pairs. The default
requests exactly five impostors per genuine pair; both seeds and counts are
recorded. This is a **sampled training holdout**, not the official hard-pair
validation/test benchmark. Its AUC cannot be compared directly to published
challenge leaderboard AUC.

Near-duplicate sensitivity uses a 64-bit DCT perceptual hash (DC bit zero), with
Hamming distance **≤6** as an explicitly unvalidated starting heuristic. The
report gives results both including all genuine pairs and excluding near
duplicates; the impostor set is unchanged. An identity whose entire photo set is
connected by near-duplicate edges is counted as **burst-like**. This flags
possible optimism; neither disconnected hashes nor different filenames prove
different sessions or days. Cropping/re-encoding can escape this check.

The report includes AUC and FNMR at 1e-2/1e-3 with **95% dog-cluster bootstrap
intervals** (300 replicates by default, recorded seed). A genuine pair receives
its dog's Poisson resampling weight; an impostor receives the product of its
two dogs' weights. Calibration and test dogs are resampled separately, and
calibration thresholds are refitted per replicate. Intervals condition on the
fixed sampled pairs. They are not binomial independent-pair intervals or proof
of a population FMR: zero observed errors can produce a degenerate bootstrap
interval without bounding unseen errors. Test ROC intervals are descriptive;
frozen-threshold test results are also reported.

The release is already nose-cropped and lacks original attempts, session labels
and human occlusion review. Consequently **true session FTC is unavailable**.
The command reports native resolution percentiles and a **pixel-gate failure
proxy**, with individual reason counts. It scores both `unscreened_benchmark`
and `pixel_gated` views. The former retains readable tiny/blurred crops for a
benchmark diagnostic; the latter applies the same native-resolution/blur/glare
gates as the capture bench. Neither view claims verified anatomy or no occlusion.
Many small released crops failing a clinic capture gate is a dataset/capture
mismatch, not a measured clinic capture failure rate.

## Phase B: trained matchers on the same split

Phase B ([#249](https://github.com/namma-indies/app/issues/249)) asks whether a
permissively licensed, trained matcher beats the 2022 challenge entries on a
fair comparison. It lives in `noseprint/phase_b/` and is run as
`python -m noseprint.phase_b <command>`. It needs
`requirements-phase-b.txt` (PyTorch, torchvision, timm) in the separate bench
environment; MPS, CUDA and CPU all work. Nothing trained here ships.

**Protocol, frozen before any held-out scoring.** `protocol` rebuilds the Phase
A seed-236 cohorts and the identical held-out pair list (same cohort and
dataset digests as the Phase A report), and splits the 3,000 calibration dogs
once more, dog-disjoint and deterministic, into train and validation dogs
(validation fraction 0.2). Train dogs train models; validation pairs select
every backbone, pooling, preprocessing, test-time augmentation, head, epoch and
fusion weight, and calibrate the frozen thresholds. Held-out pairs are scored
once, by `heldout`, for methods written by `freeze` into hashed JSON files.
`heldout` keeps a lock in its work directory and refuses a second run unless
`--override-guard --reason TEXT` is given; the reason is logged in the lock and
the report. The secondary `hard-impostors` view picks, for every held-out
genuine pair, the most similar other-dog images under the frozen Phase A
DINOv2-S ONNX score, so that impostors are look-alikes rather than random dogs.

**Commands.** `extract` caches frozen-backbone features (three poolings per
crop) for a spec `BACKBONE@SIZE:RESIZE:COLOR[:flip]`; only backbones on the
licence-reviewed list in `features.py` load. `sweep-frozen` compares spec
groups (members joined by `+` are averaged as test-time augmentation),
poolings and PCA whitening fitted on train dogs, on validation pairs.
`train-head` fits a small sub-center ArcFace/CosFace/circle head on cached
train-dog features. `sift` scores pair lists with the Phase A SIFT matcher and
`fusion` fits a two-feature logistic fusion with a dog-disjoint two-fold check
inside validation. `finetune` trains a backbone end to end with recipe `dino`
(DINOv2, CLS, BN neck, sub-center ArcFace) or `paper` (a compact
re-implementation of the Pet-ReID-IMAG recipe: ResNeSt, GeM, BN neck,
cosine-softmax + pair-wise circle + batch-hard triplet + smoothed CE, Adam,
warm-up, frozen backbone for the first iterations, delayed cosine decay, P x K
identity batches and that config's augmentation list). Runs checkpoint every
epoch and resume from `last.pt`; `best.pt` is the validation-selected model
and is loaded into the feature cache by hash (`:ckpt=SHA256`).

```sh
P=~/.cache/noseprint   # private cache outside the checkout; never committed
python -m noseprint.phase_b protocol $P/data/dir_train --out $P/runs/protocol.json
python -m noseprint.phase_b extract --protocol $P/runs/protocol.json --cache $P/features \
  --backbone vit_small_patch14_dinov2.lvd142m --flip
python -m noseprint.phase_b sweep-frozen --protocol $P/runs/protocol.json --cache $P/features \
  --group "vit_small_patch14_dinov2.lvd142m@224:full:rgb+vit_small_patch14_dinov2.lvd142m@224:full:rgb:flip" \
  --whiten-dims 0 128 --out $P/results/sweep.json
python -m noseprint.phase_b finetune --protocol $P/runs/protocol.json --run-dir $P/runs/resnest50 \
  --backbone resnest50d.in1k --recipe paper --size 224
python -m noseprint.phase_b freeze --name ours --group "..." --pooling cls --head $P/runs/head.pt \
  --protocol $P/runs/protocol.json --cache $P/features --out $P/runs/method-ours.json
python -m noseprint.phase_b heldout --protocol $P/runs/protocol.json --cache $P/features \
  --method $P/runs/method-ours.json $P/runs/method-paper.json --hard $P/runs/hard-impostors.json \
  --sift $P/results/sift.json --work-dir $P/runs --out $P/results/heldout.json
```

Every report carries the protocol, method and hard-view digests. Metrics and
dog-cluster intervals are the Phase A ones (`metrics.py`, `uncertainty.py`).
The challenge numbers published in 2022 come from official hard pairs with
private labels; this split uses random impostors, so only the head-to-head on
the same held-out pairs is a fair comparison. The Phase B report is
[PHASE_B_REPORT.md](PHASE_B_REPORT.md).

**Checking a reviewer-supplied pair (`verify`).** `verify` scores two
originals with reviewed nose boxes (Phase A's `--box-a/--box-b`, `--nose-confirmed`,
occlusion flags) under one or more frozen method files: it calibrates the
FMR 1e-2 and 1e-3 thresholds on validation pairs, reports whether the pair
passes them, and ranks each photo's true partner against every photo of the
`--gallery` cohorts (validation and held-out, never train) as a 1:N check. It
records the Phase A capture gates, crop sizes and the downscale to the model
input. It never reads or writes the held-out lock and does not change any
frozen method; it is a smoke check, not an evaluation.

```sh
python -m noseprint.phase_b verify left.jpg right.jpg --box-a X Y W H --box-b X Y W H \
  --nose-confirmed --occlusion-a clear --occlusion-b clear \
  --protocol $P/runs/protocol.json --cache $P/features \
  --method $P/runs/method-ours.json $P/runs/method-paper.json --out $P/results/verify.json
```

## Tests

```sh
/tmp/noseprint-env/bin/python -m pytest -q -rs

# Optional local model test: generated pixels only, still no downloads.
NOSEPRINT_RUN_WEIGHT_TESTS=1 NOSEPRINT_DINOV2_WEIGHTS=/tmp/dinov2_vits14.onnx \
  /tmp/noseprint-env/bin/python -m pytest -m weights -q
```

Default tests use generated arrays only, block network connections, and skip
the weight-dependent test even if a model happens to exist. Phase B tests use
a tiny untrained timm CNN on generated 64 px images and exercise the protocol,
feature cache, heads, trainer resume, freeze and the one-run guard. The separate
`Nose-print research bench / synthetic` CI job installs the core/test
requirements plus CPU-only PyTorch, torchvision and timm, has a fifteen-minute
cap, downloads no weights, and changes no backend CI job.

## Licences

See [LICENSES.md](LICENSES.md) for every Python dependency and model, including
wheel-bundled component notices and the challenge-data caveat. Bench source is
covered by the repository's [MIT licence](../../LICENSE). No real photo, dataset,
model binary or crop is included in this repository.

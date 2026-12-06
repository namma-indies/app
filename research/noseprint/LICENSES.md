# Model and dependency licences

Checked against upstream model cards and installed distribution metadata on
2026-12-06 (Phase B rows added the same day). Scikit-learn and SciPy were
installed in the local research environment but are not imported by the bench. This inventory describes software/model licences, not permission to
collect, publish or share dog/person photographs.

| Component | Use | Licence and source |
|---|---|---|
| Bench source | All local commands | [MIT, repository licence](../../LICENSE) |
| Human boxes / occlusion review | Localization; no model or weights | Bench code MIT; annotations retain their own data permissions |
| OpenCV 4.12.0 / SIFT / RANSAC | Image decoding, quality, local features | [Apache-2.0](https://github.com/opencv/opencv/blob/4.12.0/LICENSE); SIFT is in the main library, no restricted feature weights |
| opencv-python-headless 4.12.0.88 packaging | Python wheel | [MIT packaging](https://github.com/opencv/opencv-python/blob/master/LICENSE.txt); OpenCV binary Apache-2.0; bundled components below |
| NumPy 2.2.6 | Arrays, metrics | [BSD-3-Clause](https://numpy.org/doc/2.2/license.html); bundled components below |
| DINOv2-small / ViT-S/14 | Optional global backbone, frozen | [Apache-2.0, original model card](https://github.com/facebookresearch/dinov2/blob/main/MODEL_CARD.md) |
| sefaburak/dinov2-small-onnx | Optional ONNX conversion of that backbone | [Apache-2.0, explicit export model card](https://huggingface.co/sefaburak/dinov2-small-onnx/blob/7a5e61628117b5a8bd6f5e2b2385b76da1b4582e/README.md); exact revision/digest in README and code |
| ONNX Runtime 1.23.2 | Optional CPU execution | [MIT](https://github.com/microsoft/onnxruntime/blob/v1.23.2/LICENSE) |
| pytest 8.4.2 | Tests only | [MIT](https://docs.pytest.org/en/stable/license.html) |
| PyTorch 2.15.0 | Phase B training and extraction | [BSD-3-Clause](https://github.com/pytorch/pytorch/blob/main/LICENSE); bundled components below |
| torchvision 0.29.2 | Phase B augmentation | [BSD-3-Clause](https://github.com/pytorch/vision/blob/main/LICENSE) |
| timm 1.0.31 | Phase B backbones | [Apache-2.0](https://github.com/huggingface/pytorch-image-models/blob/main/LICENSE) |
| DINOv2 ViT-S/B/L-14 and reg4 variants (`timm/*_dinov2.lvd142m`) | Phase B frozen features and fine-tuning | [Apache-2.0, Meta model card](https://github.com/facebookresearch/dinov2/blob/main/MODEL_CARD.md); timm HF cards declare Apache-2.0 |
| OpenAI CLIP ViT-B/16 (`timm/vit_base_patch16_clip_224.openai`) | Phase B frozen-feature candidate | [MIT](https://github.com/openai/CLIP/blob/main/LICENSE) |
| ConvNeXt-B (`timm/convnext_base.fb_in22k_ft_in1k`) | Phase B frozen-feature candidate | timm HF card Apache-2.0; [original FB ConvNeXt code and weights MIT](https://github.com/facebookresearch/ConvNeXt/blob/main/LICENSE) |
| ResNeSt-50d / 101e ImageNet weights (`timm/resnest*.in1k`) | Phase B paper-recipe backbone | [Apache-2.0](https://github.com/zhanghang1989/ResNeSt/blob/master/LICENSE) |
| Pet-ReID-IMAG and fast-reid | Recipe reference only; re-implemented, no code copied, no released weights used | [Apache-2.0](https://github.com/muzishen/Pet-ReID-IMAG), [Apache-2.0](https://github.com/JDAI-CV/fast-reid/blob/master/LICENSE) |
| DINOv3 and MegaDescriptor | Not used | Non-permissive licences (DINOv3 Licence; CC BY-NC-4.0) |

Transitive Python dependencies resolved by the optional model/test environments:

| Dependency | Required by | Licence |
|---|---|---|
| coloredlogs | ONNX Runtime | [MIT](https://pypi.org/project/coloredlogs/) |
| humanfriendly | coloredlogs | [MIT](https://pypi.org/project/humanfriendly/) |
| flatbuffers | ONNX Runtime | [Apache-2.0](https://github.com/google/flatbuffers/blob/master/LICENSE) |
| packaging | ONNX Runtime, pytest | [Apache-2.0 OR BSD-2-Clause](https://github.com/pypa/packaging/blob/main/LICENSE) |
| protobuf | ONNX Runtime | [BSD-3-Clause](https://github.com/protocolbuffers/protobuf/blob/main/LICENSE) |
| sympy | ONNX Runtime | [BSD-3-Clause](https://github.com/sympy/sympy/blob/master/LICENSE) |
| mpmath | sympy | [BSD-3-Clause](https://github.com/mpmath/mpmath/blob/master/LICENSE) |
| iniconfig | pytest | [MIT](https://github.com/pytest-dev/iniconfig/blob/main/LICENSE) |
| pluggy | pytest | [MIT](https://github.com/pytest-dev/pluggy/blob/main/LICENSE) |
| Pygments | pytest | [BSD-2-Clause](https://github.com/pygments/pygments/blob/master/LICENSE) |
| colorama (Windows only) | pytest | [BSD-3-Clause](https://github.com/tartley/colorama/blob/master/LICENSE.txt) |
| huggingface-hub, safetensors, hf-xet | timm weight loading | [Apache-2.0](https://github.com/huggingface/huggingface_hub/blob/main/LICENSE) |
| filelock | huggingface-hub | [Unlicense](https://github.com/tox-dev/filelock/blob/main/LICENSE) |
| fsspec | huggingface-hub, torch | [BSD-3-Clause](https://github.com/fsspec/filesystem_spec/blob/master/LICENSE) |
| httpx, httpcore, anyio, h11, idna, truststore | huggingface-hub | BSD-3-Clause (httpx, httpcore, idna), MIT (anyio, h11, truststore) |
| tqdm | huggingface-hub | [MPL-2.0 and MIT](https://github.com/tqdm/tqdm/blob/master/LICENCE) |
| PyYAML | timm | [MIT](https://github.com/yaml/pyyaml/blob/main/LICENSE) |
| Pillow | torchvision | [MIT-CMU](https://github.com/python-pillow/Pillow/blob/main/LICENSE) |
| Jinja2, MarkupSafe, networkx, typing-extensions, setuptools | torch | BSD-3-Clause (Jinja2, MarkupSafe, networkx), PSF-2.0 (typing-extensions), MIT (setuptools) |
| click, cloudpickle, narwhals | tooling pulled by torch/timm resolvers | BSD-3-Clause (click, cloudpickle), MIT (narwhals) |

The supported/tested interpreter is CPython 3.12 ([PSF-2.0 and included notices](https://docs.python.org/3.12/license.html)).
Transitive versions depend on platform/resolver; the evaluation records the core
runtime versions. Keep the installed packages' licence and notice files when
redistributing an environment. CI uses checkout/setup-python actions, both MIT;
these are build tools, not model dependencies.

## Binary wheel components

A Python wheel is not necessarily covered by its wrapper's single licence.
OpenCV wheels include a `cv2/LICENSE-3RD-PARTY.txt` covering OpenCV and bundled
codecs/libraries; the [wheel licensing section](https://pypi.org/project/opencv-python-headless/4.12.0.88/#licensing)
specifically identifies FFmpeg under **LGPL-2.1**. Headless avoids the Qt GUI
dependency; it does not remove FFmpeg. Other bundled components carry BSD, MIT,
Apache-2.0, IJG/libjpeg, libpng/zlib and their own notices, as specified in that
platform's wheel. No OpenCV wheel or FFmpeg binary is copied into this repository.

NumPy's distribution `LICENSE.txt` includes its bundled notices: BSD-3-Clause,
MIT, Apache-2.0 and Zlib components, and platform-dependent linear algebra
and runtime libraries. Wheels can include OpenBLAS (BSD-3-Clause), LAPACK
(BSD-3-Clause-Attribution),
GCC runtime (GPL-3.0 with GCC Runtime Library Exception) and quadmath (LGPL-2.1-or-later).
Consult the exact installed wheel's notices rather than assuming every wheel has
identical binary contents. ONNX Runtime also ships `ThirdPartyNotices.txt` for
its binary dependencies. PyTorch wheels bundle their own third-party notices
(`torch/share/doc` and the wheel `LICENSE`), including OpenMP, oneDNN, Eigen,
protobuf and, on CUDA builds, NVIDIA libraries under their own terms; MPS and
CPU builds carry no NVIDIA libraries. Retain these files if packaging binaries; source
dependency declarations here do not redistribute them.

## Explicit exclusions and data caveat

No SuperPoint or non-commercial feature weights, MiewID weights with no stated
licence, or AGPL animal detector is used. SIFT has no model weights. DINOv2 is a
generic backbone with an explicit permissive weight licence; it is not a
dog-nose-trained model.

**CVPR 2022 Pet Biometric Challenge / Ant Group data:** the competitor code's
Apache-2.0 licence does not license the dataset or weights. Data terms and
challenge-weight licences remain **unconfirmed**. A local format adapter does
not grant permission. The bench contains none of this data or those weights and
does not download it. Any separately authorized internal evaluation must keep
the data, crops and derived images outside the checkout, never redistribute
them, and never train anything that ships on them. Challenge weights are excluded
even from this bench. Clinic capture permissions are a separate decision too.

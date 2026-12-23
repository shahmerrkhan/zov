# Models

`pp-ocrv5_mobile_det.onnx`: PP-OCRv5 mobile text **detector** by the PaddleOCR authors (PaddlePaddle).
It only says where writing is; it reads nothing. Used by `clicky/privacy/textfind.py`.

- Source: https://huggingface.co/PaddlePaddle/PP-OCRv5_mobile_det_onnx (`inference.onnx`, revision
  e6f4fa85f00e168c862bc462aebca69eef9b3d3d), unchanged.
- SHA-256: a431985659dc921974177a95adcfbb90fd9e51989a5e04d70d0b75f597b6e61d
- Licence: Apache-2.0, as stated on the model page. The licence text is in `pp-ocrv5_mobile_det.LICENSE`
  (from https://github.com/PaddlePaddle/PaddleOCR).

## `gliner-pii/` (not in git: 673 MB)

GLiNER PII base by Knowledgator: a second finder of private values, next to the hiding rules. It is given the
words tesseract read and says which are private. Used by `clicky/privacy/pii.py`, in a helper process.
Without it, only the rules run. Loaded, it takes about 1 GB of memory.

To install it, put these two files in `clicky/privacy/models/gliner-pii/`:

- `model.onnx`: `onnx/model.onnx` from https://huggingface.co/knowledgator/gliner-pii-base-v1.0
  (seen at revision 5401231a6168725c3e8c7255a8992d6160db4f3d), unchanged.
  SHA-256: c6ccec44625d46bfe3191152e41d6564b69bc9d4313b7f3e419e8372679e9fed
- `tokenizer.json`: from the same repository.
  SHA-256: ee028763434d18611c1c36356ea1d050e90a9fa94ede57fac48b39f85f818ad1
- Licence: Apache-2.0, as stated on the model page.

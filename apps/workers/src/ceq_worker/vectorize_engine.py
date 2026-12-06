"""Unlimited-SVG on a CPU (or a GPU): load the pinned model, write SVG for an image.

Only this module imports torch and transformers, and only when a worker starts
the engine; the lease client, the sanitizer and the tests never need them.

What it does differently from the upstream examples, and why:

- **No ``.cuda()``.** The model's own ``infer`` helper hard-codes CUDA, and one
  line of its ``forward`` moves a mask with ``.cuda()``. This module builds the
  inputs itself, exactly as ``infer`` does for a 2048 x 2048 global view
  without tiles, and rewrites that one line to follow the embeddings' device.
  The rewrite is asserted to match exactly once, on a file whose SHA-256 is
  pinned per model revision, so a different upstream file fails closed.
- **float32 on a CPU.** The cluster's CPUs have no native bfloat16; float32 is
  the fast path there. On a GPU the weights stay bfloat16.
- **Stoppable.** Generation runs in a worker thread; a cancel or a deadline
  stops it at the next token, so the next job never waits on an abandoned one.
"""

from __future__ import annotations

import contextlib
import math
import platform
import shutil
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from PIL import Image, ImageOps

PROMPT = "<image> SVG:"
IMAGE_TOKEN = "<image>"
IMAGE_TOKEN_ID = 128815
CANVAS = 2048
PATCH_SIZE = 16
DOWNSAMPLE_RATIO = 4
STOP_TEXT = "<｜end▁of▁sentence｜>"

MODELING_FILE = "modeling_unlimitedsvg.py"
# SHA-256 of the model's modeling file at each revision this worker has been
# checked against. A revision missing here is refused at start: raising the
# pin means re-reading that file and confirming the one-line rewrite below.
MODELING_SHA256: dict[str, str] = {
    "b639846504cd82058351bd2db65da17c4a848b6c": (
        "70441ac5ab818a2f0f20b310f82b928939e26dc32d0d2c3a4d1a7c1b8b3f2911"
    ),
}
CUDA_MASK_LINE = "images_seq_mask[idx].unsqueeze(-1).cuda()"
DEVICE_MASK_LINE = "images_seq_mask[idx].unsqueeze(-1).to(inputs_embeds.device)"

# Files fetched from the model repository. Weights are linked, not copied.
CODE_AND_CONFIG = (
    "LICENSE",
    "config.json",
    "configuration_deepseek_v2.py",
    "conversation.py",
    "deepencoder.py",
    "modeling_deepseekv2.py",
    MODELING_FILE,
    "processor_config.json",
    "special_tokens_map.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "model.safetensors.index.json",
)
WEIGHTS_PATTERN = "model-*.safetensors"

Finish = Literal["eos", "length", "stopped", "timeout"]


class ModelSetupError(RuntimeError):
    """The model cannot be prepared on this machine as pinned."""


@dataclass
class Generation:
    """One run of the model over one image."""

    text: str
    new_tokens: int
    finish: Finish
    prefill_seconds: float
    decode_seconds: float

    @property
    def tokens_per_second(self) -> float | None:
        if self.new_tokens <= 1 or self.decode_seconds <= 0:
            return None
        return round((self.new_tokens - 1) / self.decode_seconds, 2)

    def as_metadata(self) -> dict[str, Any]:
        return {
            "new_tokens": self.new_tokens,
            "finish": self.finish,
            "prefill_seconds": round(self.prefill_seconds, 2),
            "decode_seconds": round(self.decode_seconds, 2),
            "tokens_per_second": self.tokens_per_second,
        }


def patch_modeling_source(source: str) -> str:
    """Make the model's forward pass follow the embeddings' device.

    Exactly one occurrence must exist; anything else means the upstream file is
    not the one this worker was checked against.
    """
    count = source.count(CUDA_MASK_LINE)
    if count != 1:
        raise ModelSetupError(
            f"expected the CUDA mask line once in {MODELING_FILE}, found it {count} times"
        )
    return source.replace(CUDA_MASK_LINE, DEVICE_MASK_LINE)


def _sha256(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def prepare_model_dir(model_id: str, revision: str, cache_dir: str) -> Path:
    """Download the pinned revision once and lay out a patched copy to load from."""
    expected = MODELING_SHA256.get(revision)
    if expected is None:
        raise ModelSetupError(
            f"revision {revision} has no checked fingerprint in MODELING_SHA256; "
            "check its modeling file and add it before running it"
        )
    from huggingface_hub import snapshot_download

    snapshot = Path(
        snapshot_download(
            model_id,
            revision=revision,
            cache_dir=cache_dir,
            allow_patterns=[*CODE_AND_CONFIG, WEIGHTS_PATTERN],
        )
    )
    modeling = snapshot / MODELING_FILE
    actual = _sha256(modeling)
    if actual != expected:
        raise ModelSetupError(
            f"{MODELING_FILE} at {revision} has SHA-256 {actual}, expected {expected}"
        )

    target = Path(cache_dir) / "patched" / revision
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    for name in CODE_AND_CONFIG:
        source = snapshot / name
        if not source.exists():
            raise ModelSetupError(f"{name} is missing from {model_id}@{revision}")
        if name == MODELING_FILE:
            (target / name).write_text(
                patch_modeling_source(source.read_text(encoding="utf-8")), encoding="utf-8"
            )
        else:
            shutil.copyfile(source, target / name)
    weights = sorted(snapshot.glob(WEIGHTS_PATTERN))
    if not weights:
        raise ModelSetupError(f"no weights found for {model_id}@{revision}")
    for weight in weights:
        (target / weight.name).symlink_to(weight.resolve())
    return target


def _cpu_model() -> str:
    with contextlib.suppress(OSError):
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    return platform.processor() or platform.machine()


class UnlimitedSVGEngine:
    """The loaded model. One generation at a time."""

    def __init__(
        self,
        *,
        model_id: str,
        revision: str,
        cache_dir: str,
        device: str = "auto",
        dtype: str = "auto",
        threads: int = 0,
    ) -> None:
        self.model_id = model_id
        self.revision = revision
        self._cache_dir = cache_dir
        self._device_setting = device
        self._dtype_setting = dtype
        self._threads = threads
        self._lock = threading.Lock()
        self._model: Any = None
        self._tokenizer: Any = None
        self._module: Any = None
        self._torch: Any = None
        self.device = "cpu"
        self.dtype_name = "float32"

    # --- loading --------------------------------------------------------

    def load(self) -> None:
        import torch
        from safetensors import safe_open
        from safetensors.torch import load_file
        from transformers import AutoModel, AutoTokenizer

        self._torch = torch
        if self._threads:
            torch.set_num_threads(self._threads)
        if self._device_setting == "cuda" and not torch.cuda.is_available():
            raise ModelSetupError("VECTORIZE_DEVICE=cuda but torch sees no GPU")
        use_cuda = self._device_setting == "cuda" or (
            self._device_setting == "auto" and torch.cuda.is_available()
        )
        self.device = "cuda" if use_cuda else "cpu"
        if self._dtype_setting == "auto":
            self.dtype_name = "bfloat16" if use_cuda else "float32"
        else:
            self.dtype_name = self._dtype_setting
        dtype = getattr(torch, self.dtype_name)

        model_dir = prepare_model_dir(self.model_id, self.revision, self._cache_dir)
        started = time.monotonic()
        self._tokenizer = AutoTokenizer.from_pretrained(str(model_dir), trust_remote_code=True)
        # Same as the upstream example: a single shard saved without metadata
        # cannot be streamed by transformers, so it is read whole first.
        options: dict[str, Any] = {"low_cpu_mem_usage": True}
        weights = sorted(model_dir.glob(WEIGHTS_PATTERN))
        if len(weights) == 1:
            with safe_open(str(weights[0]), framework="pt", device="cpu") as shard:
                metadata = shard.metadata()
            if metadata is None:
                options = {"low_cpu_mem_usage": False, "state_dict": load_file(str(weights[0]))}
        model = AutoModel.from_pretrained(
            str(model_dir),
            trust_remote_code=True,
            use_safetensors=True,
            torch_dtype=dtype,
            attn_implementation="eager",
            **options,
        )
        options.clear()
        self._model = model.eval().to(self.device)
        self._module = sys.modules[type(self._model).__module__]
        print(
            f"🧠 {self.model_id}@{self.revision[:12]} loaded on {self.device} "
            f"({self.dtype_name}, {torch.get_num_threads()} threads) "
            f"in {time.monotonic() - started:.0f}s"
        )

    def describe(self) -> dict[str, Any]:
        torch = self._torch
        info: dict[str, Any] = {
            "device": self.device,
            "dtype": self.dtype_name,
            "cpu": _cpu_model(),
        }
        if torch is not None:
            info["threads"] = torch.get_num_threads()
            info["torch"] = torch.__version__
            if self.device == "cuda":
                info["gpu"] = torch.cuda.get_device_name(0)
        with contextlib.suppress(Exception):
            import transformers

            info["transformers"] = transformers.__version__
        return info

    # --- inputs ---------------------------------------------------------

    def _inputs(self, image: Image.Image) -> tuple[Any, Any, Any, Any, Any]:
        """Token ids, image mask and tensors, as the model's ``infer`` builds them
        for one 2048 x 2048 global view without tiles (``crop_mode=False``)."""
        torch, module, tokenizer = self._torch, self._module, self._tokenizer
        dtype = getattr(torch, self.dtype_name)
        conversation = [
            {"role": "<|User|>", "content": PROMPT},
            {"role": "<|Assistant|>", "content": ""},
        ]
        prompt = module.format_messages(
            conversations=conversation, sft_format="plain", system_prompt=""
        )
        transform = module.BasicImageTransform(
            mean=(0.5, 0.5, 0.5), std=(0.5, 0.5, 0.5), normalize=True
        )
        splits = prompt.split(IMAGE_TOKEN)
        if len(splits) != 2:
            raise ModelSetupError(f"the prompt template has {len(splits) - 1} image slots, not 1")

        ids: list[int] = []
        mask: list[bool] = []
        head = module.text_encode(tokenizer, splits[0], bos=False, eos=False)
        ids += head
        mask += [False] * len(head)

        global_view = ImageOps.pad(
            image, (CANVAS, CANVAS), color=tuple(int(x * 255) for x in transform.mean)
        )
        images_ori = transform(global_view).to(dtype).unsqueeze(0)
        queries = math.ceil((CANVAS // PATCH_SIZE) / DOWNSAMPLE_RATIO)
        image_tokens = ([IMAGE_TOKEN_ID] * queries + [IMAGE_TOKEN_ID]) * queries + [IMAGE_TOKEN_ID]
        ids += image_tokens
        mask += [True] * len(image_tokens)

        tail = module.text_encode(tokenizer, splits[-1], bos=False, eos=False)
        ids += tail
        mask += [False] * len(tail)

        input_ids = torch.LongTensor([0, *ids])
        seq_mask = torch.tensor([False, *mask], dtype=torch.bool)
        images_crop = torch.zeros((1, 3, CANVAS, CANVAS), dtype=dtype)
        spatial = torch.tensor([[1, 1]], dtype=torch.long)
        return input_ids, seq_mask, images_ori, images_crop, spatial

    # --- generation -----------------------------------------------------

    def generate(
        self,
        image: Image.Image,
        *,
        temperature: float,
        max_new_tokens: int,
        stop: threading.Event,
        deadline: float,
    ) -> Generation:
        """Write SVG source for ``image``. Blocking; run it in a thread."""
        if self._model is None:
            raise RuntimeError("the engine is not loaded")
        torch = self._torch
        from transformers import StoppingCriteria, StoppingCriteriaList
        from transformers.generation.streamers import BaseStreamer

        reason: dict[str, Finish] = {}

        class Halt(StoppingCriteria):
            def __call__(self, input_ids, scores, **kwargs):  # type: ignore[no-untyped-def]
                if stop.is_set():
                    reason.setdefault("why", "stopped")
                elif time.monotonic() > deadline:
                    reason.setdefault("why", "timeout")
                halt = "why" in reason
                return torch.full((input_ids.shape[0],), halt, dtype=torch.bool, device=input_ids.device)

        class Clock(BaseStreamer):
            """Times the prefill (up to the first new token) and the decode."""

            def __init__(self) -> None:
                self.calls = 0
                self.first_token_at: float | None = None

            def put(self, value):  # type: ignore[no-untyped-def]
                self.calls += 1
                if self.calls == 2:  # the first call carries the prompt
                    self.first_token_at = time.monotonic()

            def end(self) -> None:
                pass

        with self._lock:
            input_ids, seq_mask, images_ori, images_crop, spatial = self._inputs(image)
            device = self.device
            kwargs: dict[str, Any] = {
                "images": [(images_crop.to(device), images_ori.to(device))],
                "images_seq_mask": seq_mask.unsqueeze(0).to(device),
                "images_spatial_crop": spatial,
                "eos_token_id": self._tokenizer.eos_token_id,
                "max_new_tokens": max_new_tokens,
                "no_repeat_ngram_size": 0,
                "repetition_penalty": 1.0,
                "use_cache": True,
                "stopping_criteria": StoppingCriteriaList([Halt()]),
            }
            if temperature > 0:
                kwargs.update(do_sample=True, temperature=temperature, top_k=0, top_p=1.0)
            else:
                kwargs.update(do_sample=False)
            clock = Clock()
            kwargs["streamer"] = clock
            started = time.monotonic()
            with torch.inference_mode():
                output_ids = self._model.generate(input_ids.unsqueeze(0).to(device), **kwargs)
            finished = time.monotonic()

        prompt_length = input_ids.shape[0]
        generated = output_ids[0, prompt_length:]
        new_tokens = int(generated.shape[0])
        text = self._tokenizer.decode(generated)
        if text.endswith(STOP_TEXT):
            text = text[: -len(STOP_TEXT)]
        if new_tokens and int(generated[-1]) == self._tokenizer.eos_token_id:
            finish: Finish = "eos"
        else:
            finish = reason.get("why", "length")
        first = clock.first_token_at or finished
        return Generation(
            text=text.strip(),
            new_tokens=new_tokens,
            finish=finish,
            prefill_seconds=first - started,
            decode_seconds=finished - first,
        )

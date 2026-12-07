# Vectorize: image → editable SVG (Unlimited-SVG)

CEQ redraws a raster image (a logo, an icon, a diagram, an illustration, a
photo) as SVG source: paths, shapes, gradients and text a designer can edit,
not a traced bitmap. The model is Baidu's
[Unlimited-SVG](https://github.com/baidu/Unlimited-SVG) (MIT, code and weights),
run on CEQ's own workers.

**Status:** deployed 2026-12-06 (ceq#114) and **switched off**
(`VECTORIZE_ENABLED=false`). The route is live: `api.ceq.lol/v1/vectorize`
answers 401 without a token, and a signed-in request gets 503 until the switch
is on. The `vectorize` kind is in the database's constraint. No worker runs yet,
so the model has not run on the cluster. The worker's Deployment, its
credentials and the capacity it uses are the next change (see
[Turning it on](#turning-it-on)). No speed or quality figure below is a
measurement until that first run reports one.

## Why it is shaped this way

- **A job kind, not a ComfyUI template.** There is no maintained ComfyUI node
  for this model. A `vectorize` job kind (RFC 0061 capability leases) runs it in
  a dedicated worker that asks only for that kind, so it never receives a
  ComfyUI graph and a GPU worker never receives its jobs.
- **Asynchronous, not `/v1/render`.** A complex image needs more than 10,000
  output tokens. On a CPU that is minutes, too long to hold a request open.
  The caller polls `GET /v1/jobs/{id}` (or its WebSocket stream) like any job.
- **On our machines, not a hosted API.** Callers' images stay on CEQ's storage
  and CEQ's nodes.
- **CPU first.** The model is a mixture of experts: about 3.3B parameters in
  all, about 0.5B active per token. That makes CPU inference practical where a
  dense model of the same size would not be. The worker runs on CPU nodes now;
  the same code uses a GPU when a node has one.

## API

### `GET /v1/vectorize/info`

Whether the route accepts work, and its limits: `enabled`, `model_id`,
`model_revision`, `preprocess`, `formats`, `max_upload_bytes`, `max_side_px`,
`max_pixels`, `default_max_new_tokens`, `max_new_tokens`.

### `POST /v1/vectorize`

Multipart form. Any signed-in user or a service client with the render scope.

| Field | Default | Meaning |
|---|---|---|
| `file` | required | One PNG, JPEG or WebP image. Not animated. |
| `temperature` | `0` | `0` is greedy decoding (logos, icons, diagrams). `0.5`–`0.8` suits photos, where greedy decoding can repeat itself until it runs out of tokens. |
| `max_new_tokens` | `VECTORIZE_DEFAULT_MAX_NEW_TOKENS` (12000) | Between 256 and `VECTORIZE_MAX_NEW_TOKENS` (30000). A run that reaches it without closing the `<svg>` fails and says so. |

Answers:

- `202` with `{job_id, status, reused: false, poll_url, model_id,
  model_revision, source_sha256, message}`: a new job is queued.
- `200` with the same body and `reused: true`: the same caller sent the same
  image bytes with the same settings at temperature 0 within
  `VECTORIZE_REUSE_TTL_SECONDS` (30 days), and that job is queued, running or
  completed. Greedy decoding would write the same SVG again, so CEQ hands back
  the earlier job instead of charging for a second run. A sampled request
  (temperature above 0) always runs.
- `503` while switched off, when storage is not configured, or when the queue
  cannot take the job (the job is then marked failed and its credits refunded).
- `413` over `VECTORIZE_MAX_UPLOAD_MB` (20). `415` for another format. `422`
  for an empty, damaged or truncated file, a side under
  `VECTORIZE_MIN_SIDE_PX` (16) or over `VECTORIZE_MAX_SIDE_PX` (8192), more
  than `VECTORIZE_MAX_PIXELS` (40 million) pixels, or out-of-range settings.
- `429` past the caller's active-job quota (`MAX_ACTIVE_JOBS_PER_USER`).

The finished job has one output, `vectorized.svg` (`image/svg+xml`), with its
declared width and height. The job's metadata records the model revision, the
runtime (device, dtype, CPU model, threads), the token count, prefill and
decode times, tokens per second, and what the sanitizer removed.

### Credits

`vectorize` has its own price, `GPU_JOB_CREDIT_COST_VECTORIZE` (25), charged
only when `GPU_JOB_CREDIT_DEBITS_ENABLED` is on, like every other kind. The
figure is a placeholder until the first measured runs; pricing is an owner
decision.

## How a job runs

1. The API reads the upload's header with Pillow and checks the format, the
   frame count and the size **before** decoding any pixels, then verifies the
   file. It stores it once at `inputs/vectorize/<sha256>.<ext>`
   (`Cache-Control: private, no-store`); the same bytes are never stored twice.
2. The job carries a closed set of parameters: the model and its pinned
   revision, the image preparation (`pad-2048-gray127-bicubic-v1`), the source
   URI and its SHA-256, the format and size, temperature and token limit. It
   waits on `ceq:jobs:pending:vectorize`.
3. The vectorize worker leases it (`capabilities: ["vectorize"]`), refuses it
   if it was made for another model revision or another preparation, and reads
   the source through `POST /v1/worker/jobs/{id}/download-url`. That route
   signs, for a `vectorize` job, only the job's own `source_uri`, and only
   under `inputs/vectorize/`. The worker checks the bytes against the job's
   SHA-256.
4. It prepares the image the way the upstream examples do: EXIF orientation,
   transparency composited onto white, padded to 2048 × 2048 on gray (127),
   bicubic.
5. The model runs in a thread while the lease is heartbeated. A cancel, a
   lost lease or `VECTORIZE_JOB_TIMEOUT_SECONDS` (3600) stops it at the next
   token.
6. The SVG is extracted, sanitized and uploaded through a presigned URL.

## The model on a CPU

`apps/workers/src/ceq_worker/vectorize_engine.py` is the only module that
imports torch. Differences from the upstream example:

- The model's `infer` helper calls `.cuda()` throughout, and one line of its
  `forward` moves a mask with `.cuda()`. The engine builds the inputs itself,
  exactly as `infer` does for one 2048 × 2048 view without tiles, and rewrites
  that one line to follow the embeddings' device. The rewrite must match
  exactly once, in a `modeling_unlimitedsvg.py` whose SHA-256 is pinned per
  revision; any other file stops the worker at start.
- float32 on a CPU. The cluster's CPUs (Ryzen 5 3600, i5-13500) have AVX2 but
  no native bfloat16, where bfloat16 is slower, not faster. That doubles the
  weights in memory: about 13.3 GB in float32, with a peak near 20 GB while
  loading. On a GPU the weights stay bfloat16. `VECTORIZE_DTYPE=bfloat16` is
  for CPUs with AVX512-BF16 or AMX.
- `VECTORIZE_THREADS` caps torch's threads; in a pod, set it to the CPU limit.
- The weights (one 6.7 GB file) are not in the image. The worker downloads the
  pinned revision into `VECTORIZE_CACHE_DIR` on first start. Give that path a
  volume so a restart does not download them again.
- Loading needs `trust_remote_code`: the model's own Python runs in the worker.
  That code is pinned twice, by the repository revision and by the modeling
  file's SHA-256.

Before leasing anything, the worker vectorizes a small built-in drawing and
requires a valid SVG back (`VECTORIZE_SELF_TEST`, on by default). That proves
the weights, the patch and the CPU path on that machine, and logs its speed.

## SVG safety

Model output is untrusted, and an SVG opened directly in a browser runs its
scripts. `apps/workers/src/ceq_worker/svg.py` cleans every SVG before it is
stored:

- parsed with `defusedxml`: no DTD, no entities, no external references;
- an allow-list of static drawing elements. `script`, `foreignObject`, `a`,
  `image`, `feImage`, elements from other namespaces and every animation
  element are removed with their content;
- an allow-list of attributes. No `on*` handler. `href` and `xlink:href` may
  only point inside the document (`#id`). A value naming `javascript:`,
  `vbscript:`, `data:`, `expression(`, `@import` or a CSS escape, or a
  `url(...)` that is not `#id`, is removed;
- a `<style>` element survives only if it imports nothing and every `url()`
  in it is `#id`;
- comments and processing instructions are dropped, and the result must fit
  in `VECTORIZE_MAX_SVG_BYTES` (8 MiB).

## Settings

API (`apps/api`):

| Variable | Default | Meaning |
|---|---|---|
| `VECTORIZE_ENABLED` | `false` | Turns the route on. Only once a worker leases `vectorize`. |
| `VECTORIZE_MODEL_ID` | `baidu/Unlimited-SVG` | Stamped on every job. |
| `VECTORIZE_MODEL_REVISION` | `b639846504cd82058351bd2db65da17c4a848b6c` | Stamped on every job; must equal the worker's. |
| `VECTORIZE_MAX_UPLOAD_MB` | `20` | Upload limit. |
| `VECTORIZE_MAX_SIDE_PX` / `VECTORIZE_MIN_SIDE_PX` / `VECTORIZE_MAX_PIXELS` | `8192` / `16` / `40000000` | Image bounds. |
| `VECTORIZE_DEFAULT_MAX_NEW_TOKENS` / `VECTORIZE_MAX_NEW_TOKENS` | `12000` / `30000` | Token limit per run. |
| `VECTORIZE_REUSE_TTL_SECONDS` | `2592000` | How long an identical request reuses its job. |
| `GPU_JOB_CREDIT_COST_VECTORIZE` | `25` | Credits per run (when debits are on). |

Worker (`apps/workers`, `python -m ceq_worker.vectorize`):

| Variable | Default | Meaning |
|---|---|---|
| `CEQ_LEASE_URL`, `CEQ_WORKER_CLIENT_ID`, `CEQ_WORKER_CLIENT_SECRET` | — | Lease mode; the worker runs in no other mode. |
| `VECTORIZE_MODEL_ID`, `VECTORIZE_MODEL_REVISION` | as the API | Raise both together. A new revision also needs its modeling file's SHA-256 in `MODELING_SHA256`. |
| `VECTORIZE_CACHE_DIR` | `/var/cache/ceq-vectorize` | Model download and patched copy. |
| `VECTORIZE_WORK_DIR` | `/tmp/ceq-vectorize` | Per-job scratch, removed after each job. |
| `VECTORIZE_DEVICE` | `auto` | `auto`, `cpu` or `cuda`. |
| `VECTORIZE_DTYPE` | `auto` | bfloat16 on a GPU, float32 on a CPU. |
| `VECTORIZE_THREADS` | `0` | Torch threads; 0 is torch's default. |
| `VECTORIZE_JOB_TIMEOUT_SECONDS` | `3600` | Wall-clock limit for one run. |
| `VECTORIZE_SELF_TEST`, `VECTORIZE_SELF_TEST_MAX_NEW_TOKENS` | `true`, `2048` | The start-up check. |
| `VECTORIZE_MAX_SVG_BYTES` | `8388608` | Largest SVG stored. |

## Measuring a machine

```bash
python -m ceq_worker.vectorize self-test
python -m ceq_worker.vectorize bench path/to/image.png --temperature 0 --max-new-tokens 12000 --out out.svg
```

`bench` prints JSON: the runtime, the time to prepare the image, prefill and
decode seconds, tokens, tokens per second and the sanitizer's report. Run it in
the image (`apps/workers/Dockerfile.vectorize`) on the node that will host the
worker; every production job records the same figures in its metadata.

## Turning it on

Not done in this change:

1. Publish the image (`apps/workers/Dockerfile.vectorize`; CI only builds it on
   pull requests today) and add a Deployment for it: one replica, CPU and
   memory requests and limits sized from a `bench` run (plan for a 24 GiB
   memory limit), `VECTORIZE_THREADS` equal to the CPU limit, a volume at
   `VECTORIZE_CACHE_DIR`, probes and network policy (egress to the CEQ API, R2
   presigned URLs and huggingface.co for the first download).
2. A Janua worker client for it (`ceq:worker` scope).
3. Set `VECTORIZE_ENABLED=true` on the API.
4. A Studio screen. Until then, the route is usable by API callers.

## Attribution

Unlimited-SVG is published by Baidu under the MIT license; the worker fetches
the model's `LICENSE` with its weights and keeps it beside them. The model is
built on DeepSeek-OCR.

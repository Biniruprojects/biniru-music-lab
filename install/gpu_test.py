"""Installer step 6: does the graphics card really compute? Not only "is PyTorch installed" (demand 5).

install.py runs this with the new environment's Python (python -I). It loads the studio the way the studio starts
(app.rocm_env: the ROCm settings, torch.distributed, ACE-Step on the path), multiplies two 2048 x 2048 matrices on
the card in float32 and bfloat16 (what the studio uses), checks both against the processor's answer, and imports the
ACE-Step parts the studio loads (app.engine). No model: those come later with the starter pack.
The last line is RESULT {json}: ok, or why not.
"""
import json
import os
import sys
import time

STUDIO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, STUDIO)
result = {"ok": False}


def done(**values) -> None:
    result.update(values)
    print("RESULT " + json.dumps(result), flush=True)
    sys.exit(0 if result["ok"] else 1)


from app import rocm_env  # noqa: E402,F401  (before torch, as in the studio)
import torch  # noqa: E402

result.update(torch=torch.__version__, hip=getattr(torch.version, "hip", None))
print(f"torch {torch.__version__}, HIP {result['hip']}", flush=True)
if not torch.cuda.is_available():
    done(why="no_gpu")
props = torch.cuda.get_device_properties(0)
result.update(device=props.name, vram_gb=round(props.total_memory / 2**30, 1),
              arch=getattr(props, "gcnArchName", ""),
              devices=[torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())])
print(f"card 0: {props.name} ({result['arch']}), {result['vram_gb']} GB; all: {result['devices']}", flush=True)

torch.backends.cuda.matmul.allow_tf32 = False
gen = torch.Generator().manual_seed(19)
n = 2048
a, b = torch.randn(n, n, generator=gen), torch.randn(n, n, generator=gen)
cpu = []
for _ in range(3):
    t = time.perf_counter()
    ref = a @ b
    cpu.append(time.perf_counter() - t)
ga, gb = a.cuda(), b.cuda()
(ga @ gb).sum().item()  # the first sum loads the card's kernels
torch.cuda.synchronize()
t = time.perf_counter()
for _ in range(10):
    gc = ga @ gb
torch.cuda.synchronize()
gpu = (time.perf_counter() - t) / 10
scale = ref.abs().max().item()
err = (gc.cpu() - ref).abs().max().item() / scale
bf = (ga.bfloat16() @ gb.bfloat16()).float().cpu()
err_bf = (bf - ref).abs().max().item() / scale
speedup = min(cpu) / gpu if gpu > 0 else 0.0
result.update(cpu_ms=round(min(cpu) * 1000, 1), gpu_ms=round(gpu * 1000, 2), err=err, err_bf16=err_bf,
              speedup=round(speedup, 1))
print(f"float32: card {gpu * 1000:.2f} ms, processor {min(cpu) * 1000:.1f} ms, error {err:.1e}; bfloat16 error"
      f" {err_bf:.1e}", flush=True)
if not (err < 1e-3 and err_bf < 5e-2):
    done(why="wrong_result")

try:
    from app import engine  # noqa: F401  (acestep.handler, inference, llm_inference: what the studio loads)
except Exception as e:  # noqa: BLE001
    import traceback
    traceback.print_exc()
    done(why="acestep", error=repr(e)[:400])
done(ok=True)

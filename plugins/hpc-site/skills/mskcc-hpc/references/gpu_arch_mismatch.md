---
tool: sbatch --gres=gpu (componc_gpu_batch) with CUDA containers
version_observed: "clair3_v2.0.1_gpu.sif (torch inside /opt/conda/envs/clair3_v2, python 3.11); SLURM partition componc_gpu_batch as of 2026-11-26"
date: 2026-11-26
status: active
detect_cmd: |
  # Run ON the allocated GPU node, inside the container you intend to use.
  # Prints the node's compute capability and the architectures the container's
  # torch was actually compiled for. If the former is not in the latter, every
  # CUDA call in that container will fail at runtime.
  apptainer exec --nv -B /data1/greenbab /data1/greenbab/software/images/clair3_v2.0.1_gpu.sif \
    python3 -c 'import torch; print("device:", torch.cuda.get_device_name(0)); \
    print("capability:", torch.cuda.get_device_capability(0)); \
    print("compiled for:", torch.cuda.get_arch_list())'
---

# A GPU container can be handed a card it has no kernels for

`componc_gpu_batch` is heterogeneous. A plain `--gres=gpu:1` takes whatever is
free, and one of the generations in that pool is newer than the CUDA builds in
the lab's older containers.

## Symptom

The job starts, allocates a GPU, loads the model, and then dies partway in:

```
RuntimeError: CUDA error: no kernel image is available for execution on the device
CUDA kernel errors might be asynchronously reported at some other API call, so
the stacktrace below might be incorrect.
```

Two things make this more expensive than an ordinary crash:

- **It fails late.** The observed failure burned 11 minutes before the first
  CUDA kernel launch (Clair3's pileup stage). Nothing before that point touches
  a kernel, so the job looks healthy while it is already doomed.
- **In an array it is a partial failure.** Five of six tasks landed on
  supported cards and completed; one did not. `sacct` shows mostly `COMPLETED`,
  the run directory fills up, and the missing sample is easy to miss unless the
  array's states are counted. **Always count array states, never eyeball them:**
  `sacct -j <id> -X -o State -n | sort | uniq -c`.

## Cause

The container's PyTorch was compiled for a fixed list of SM architectures. The
GPU it was given is newer than every entry in that list, so no cubin matches
and the driver has no PTX to JIT from either.

Measured on `componc_gpu_batch`, 2026-11-26:

| Nodes | GPU | `clair3_v2.0.1_gpu.sif` |
|---|---|---|
| `iscb[004-006]` | A100 (sm_80) | **works** |
| `iscn[003-004]` | H200 NVL (sm_90) | **works** |
| `iscf[001,029-031]` | L40S (sm_89) | untested here |
| `iscr[001-003]` | **RTX PRO 6000 Blackwell Server Edition (sm_120)** | **fails** |

The partition's GRES names are what to match on:

```
iscn[003-004]  gpu:nvidia_h200_nvl:8
iscb[004-006]  gpu:a100:4
iscf[001,029-031]  gpu:l40s:4
iscr[001-003]  gpu:nvidia_rtx_pro_6000_blackwell_server_edition:8
```

## Fix

Exclude the generation the container cannot use, rather than pinning to one it
can — pinning to `gpu:a100:1` also gives up the H200s, which are the fastest
option for this workload.

```bash
#SBATCH --partition=componc_gpu_batch
#SBATCH --account=greenbab
#SBATCH --exclude=iscr001,iscr002,iscr003
#SBATCH --gres=gpu:1
```

Resubmit only the failed array index, which `sbatch --array=<n>` does without
editing the script:

```bash
sbatch --array=6 path/to/job.sh
```

For a container you control, the durable fix is to rebuild it with the newer
architecture in `TORCH_CUDA_ARCH_LIST` (append `12.0` for Blackwell), or to
include PTX so the driver can JIT. For a third-party image, exclusion is the
only option.

## Verification

Before trusting a long GPU run on this partition:

```bash
# 1. the architectures the container can actually execute
srun -p componc_gpu_batch -A greenbab --gres=gpu:1 --pty \
  apptainer exec --nv -B /data1/greenbab <image>.sif \
  python3 -c 'import torch; print(torch.cuda.get_device_name(0), \
    torch.cuda.get_device_capability(0), torch.cuda.get_arch_list())'

# 2. after an array finishes, COUNT the states
sacct -j <jobid> -X -o State -n | sort | uniq -c
```

A clean run shows the node's capability inside `get_arch_list()`, and the array
count shows one state with the expected number of tasks.

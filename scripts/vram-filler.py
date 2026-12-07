#!/usr/bin/env python3
# scripts/vram-filler.py — holds a fixed DEVICE_LOCAL allocation on the NVIDIA
# card until killed; reports what it holds. No game material.
# --dry-run / --self-test allocates nothing and exits 0.

import sys
import os
import signal
import time
import argparse

# Try to import pynvml; fall back to nvidia-smi parsing if unavailable
try:
    import pynvml
    HAS_PYNVML = True
except ImportError:
    HAS_PYNVML = False


def nvml_init():
    if not HAS_PYNVML:
        return False
    try:
        pynvml.nvmlInit()
        return True
    except pynvml.NVMLError:
        return False


def nvml_shutdown():
    if HAS_PYNVML:
        try:
            pynvml.nvmlShutdown()
        except pynvml.NVMLError:
            pass


def get_device_index():
    """Get the NVIDIA GPU index to use. Respects PLUTO_GPU_INDEX."""
    idx = os.environ.get("PLUTO_GPU_INDEX")
    if idx is not None:
        try:
            device = int(idx)
        except ValueError:
            raise SystemExit(
                "vram-filler: PLUTO_GPU_INDEX must be a non-negative integer, got %r" % idx
            )
        if device < 0:
            raise SystemExit(
                "vram-filler: PLUTO_GPU_INDEX must be a non-negative integer, got %r" % idx
            )
        return device
    return 0


def allocate_vram_pynvml(device_index, size_mib):
    """Allocate DEVICE_LOCAL memory using pynvml. Returns handle or None."""
    if not HAS_PYNVML:
        return None
    try:
        handle = pynvml.nvmlDeviceGetHandleByIndex(device_index)
        # Allocate using nvmlDeviceAllocMemory (requires CUDA context)
        # pynvml doesn't expose a direct allocation API for DEVICE_LOCAL
        # We'll use a different approach: create a CUDA context and allocate
        return None  # pynvml alone can't allocate DEVICE_LOCAL memory
    except pynvml.NVMLError:
        return None


def allocate_vram_cuda(device_index, size_mib):
    """Allocate DEVICE_LOCAL memory using CUDA runtime via ctypes."""
    try:
        import ctypes
        import ctypes.util

        # Load libcuda
        libcuda_path = ctypes.util.find_library("cuda")
        if not libcuda_path:
            # Try common paths
            for p in ["/usr/lib/x86_64-linux-gnu/libcuda.so", "/usr/lib/libcuda.so", "/usr/local/cuda/lib64/libcuda.so"]:
                if os.path.exists(p):
                    libcuda_path = p
                    break
        if not libcuda_path:
            return None

        libcuda = ctypes.CDLL(libcuda_path)

        # The 64-bit _v2 entry points: the unversioned cuMemAlloc takes a
        # 32-bit size (4 GiB overflows to 0) and cuMemFree/cuCtxDestroy take
        # the old context/pointer widths. Types are explicit so ctypes does
        # not pass a 4 GiB Python int as a 32-bit c_int.
        cu_uint64 = ctypes.c_uint64
        libcuda.cuInit.argtypes = [ctypes.c_uint]
        libcuda.cuInit.restype = ctypes.c_int
        libcuda.cuDeviceGet.argtypes = [ctypes.POINTER(ctypes.c_int), ctypes.c_int]
        libcuda.cuDeviceGet.restype = ctypes.c_int
        libcuda.cuCtxCreate_v2.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint, ctypes.c_int]
        libcuda.cuCtxCreate_v2.restype = ctypes.c_int
        libcuda.cuMemAlloc_v2.argtypes = [ctypes.POINTER(cu_uint64), ctypes.c_size_t]
        libcuda.cuMemAlloc_v2.restype = ctypes.c_int
        libcuda.cuMemFree_v2.argtypes = [cu_uint64]
        libcuda.cuMemFree_v2.restype = ctypes.c_int
        libcuda.cuCtxDestroy_v2.argtypes = [ctypes.c_void_p]
        libcuda.cuCtxDestroy_v2.restype = ctypes.c_int

        CUDA_SUCCESS = 0
        if libcuda.cuInit(0) != CUDA_SUCCESS:
            return None

        cu_device = ctypes.c_int()
        if libcuda.cuDeviceGet(ctypes.byref(cu_device), device_index) != CUDA_SUCCESS:
            return None

        cu_context = ctypes.c_void_p()
        if libcuda.cuCtxCreate_v2(ctypes.byref(cu_context), 0, cu_device) != CUDA_SUCCESS:
            return None

        size_bytes = size_mib * 1024 * 1024
        cu_ptr = cu_uint64()
        if libcuda.cuMemAlloc_v2(ctypes.byref(cu_ptr), size_bytes) != CUDA_SUCCESS:
            libcuda.cuCtxDestroy_v2(cu_context)
            return None

        return (libcuda, cu_context, cu_ptr, size_bytes)

    except Exception:
        return None


def free_vram_cuda(alloc):
    """Free the allocated memory."""
    if alloc is None:
        return
    libcuda, cu_context, cu_ptr, size_bytes = alloc
    try:
        libcuda.cuMemFree_v2(cu_ptr)
        libcuda.cuCtxDestroy_v2(cu_context)
    except Exception:
        pass


def get_vram_info_nvidia_smi(device_index):
    """Get VRAM info using nvidia-smi."""
    try:
        import subprocess
        cmd = ["nvidia-smi"]
        if device_index is not None:
            cmd.extend(["-i", str(device_index)])
        cmd.extend(["--query-gpu=memory.total,memory.used,memory.free", "--format=csv,noheader,nounits"])
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        if result.returncode == 0:
            line = result.stdout.strip()
            if line:
                total, used, free = map(int, line.split(","))
                return {"total_mib": total, "used_mib": used, "free_mib": free}
    except Exception:
        pass
    return None


def signal_handler(signum, frame):
    """Handle shutdown signals."""
    raise KeyboardInterrupt()


def main():
    parser = argparse.ArgumentParser(
        description="Hold a fixed DEVICE_LOCAL allocation on the NVIDIA card until killed."
    )
    parser.add_argument(
        "--size-mib",
        type=int,
        default=4096,
        help="Size of allocation in MiB (default: 4096)"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be allocated without allocating"
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Run self-test (allocates nothing, exits 0 on success)"
    )
    parser.add_argument(
        "--device-index",
        type=int,
        default=None,
        help="GPU device index (default: PLUTO_GPU_INDEX or 0)"
    )

    args = parser.parse_args()

    if args.self_test:
        # Self-test: verify imports work, nvidia-smi available, CUDA loadable
        ok = True
        if not HAS_PYNVML:
            print("Self-test: pynvml not available (OK, will use nvidia-smi/CUDA fallback)", file=sys.stderr)
        else:
            print("Self-test: pynvml available", file=sys.stderr)

        # Check nvidia-smi
        try:
            import subprocess
            subprocess.run(["nvidia-smi", "-L"], capture_output=True, timeout=5, check=True)
            print("Self-test: nvidia-smi available", file=sys.stderr)
        except Exception as e:
            print(f"Self-test: nvidia-smi not available: {e}", file=sys.stderr)
            ok = False

        # Check CUDA library
        try:
            import ctypes.util
            libcuda_path = ctypes.util.find_library("cuda")
            if libcuda_path:
                print(f"Self-test: libcuda at {libcuda_path}", file=sys.stderr)
            else:
                for p in ["/usr/lib/x86_64-linux-gnu/libcuda.so", "/usr/lib/libcuda.so", "/usr/local/cuda/lib64/libcuda.so"]:
                    if os.path.exists(p):
                        libcuda_path = p
                        print(f"Self-test: libcuda at {libcuda_path}", file=sys.stderr)
                        break
                else:
                    print("Self-test: libcuda not found", file=sys.stderr)
                    ok = False
        except Exception as e:
            print(f"Self-test: CUDA check failed: {e}", file=sys.stderr)
            ok = False

        if ok:
            print("Self-test: PASSED")
            return 0
        else:
            print("Self-test: FAILED")
            return 1

    if args.dry_run:
        # Dry run: show what would happen
        device_idx = args.device_index if args.device_index is not None else get_device_index()
        info = get_vram_info_nvidia_smi(device_idx)
        if info:
            print(f"Dry-run: Would allocate {args.size_mib} MiB DEVICE_LOCAL on GPU {device_idx}")
            print(f"  Card: {info['total_mib']} MiB total, {info['used_mib']} MiB used, {info['free_mib']} MiB free")
            if info['free_mib'] < args.size_mib:
                print(f"  WARNING: Only {info['free_mib']} MiB free, allocation may fail or OOM")
        else:
            print(f"Dry-run: Would allocate {args.size_mib} MiB DEVICE_LOCAL on GPU {device_idx}")
            print("  Could not query card memory (nvidia-smi failed)")
        return 0

    # Real allocation
    device_idx = args.device_index if args.device_index is not None else get_device_index()
    size_mib = args.size_mib

    # Set up signal handlers
    signal.signal(signal.SIGTERM, signal_handler)
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGHUP, signal_handler)

    # Report initial state
    info = get_vram_info_nvidia_smi(device_idx)
    if info:
        print(f"vram-filler: GPU {device_idx}: {info['total_mib']} MiB total, {info['used_mib']} MiB used, {info['free_mib']} MiB free", file=sys.stderr)
        print(f"vram-filler: Allocating {size_mib} MiB DEVICE_LOCAL...", file=sys.stderr)
    else:
        print(f"vram-filler: GPU {device_idx}: allocating {size_mib} MiB DEVICE_LOCAL...", file=sys.stderr)

    # Try CUDA allocation
    alloc = allocate_vram_cuda(device_idx, size_mib)
    if alloc is None:
        print("vram-filler: ERROR: Failed to allocate DEVICE_LOCAL memory (CUDA unavailable or OOM)", file=sys.stderr)
        return 1

    libcuda, cu_context, cu_ptr, size_bytes = alloc
    print(f"vram-filler: Allocated {size_mib} MiB at 0x{cu_ptr.value:x}", file=sys.stderr)

    # Report after allocation
    info = get_vram_info_nvidia_smi(device_idx)
    if info:
        print(f"vram-filler: After allocation: {info['used_mib']} MiB used, {info['free_mib']} MiB free", file=sys.stderr)

    # Hold until signal
    try:
        while True:
            time.sleep(60)
            # Periodic status report
            info = get_vram_info_nvidia_smi(device_idx)
            if info:
                print(f"vram-filler: Holding {size_mib} MiB; card: {info['used_mib']} MiB used, {info['free_mib']} MiB free", file=sys.stderr)
    except KeyboardInterrupt:
        print("vram-filler: Signal received, releasing allocation...", file=sys.stderr)
    finally:
        free_vram_cuda(alloc)
        info = get_vram_info_nvidia_smi(device_idx)
        if info:
            print(f"vram-filler: Released. Card: {info['used_mib']} MiB used, {info['free_mib']} MiB free", file=sys.stderr)
        else:
            print("vram-filler: Released.", file=sys.stderr)

    return 0


if __name__ == "__main__":
    sys.exit(main())
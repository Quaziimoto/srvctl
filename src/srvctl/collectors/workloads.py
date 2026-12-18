"""Detect virtual machines and AI runtimes from the process table.

Detection is intentionally heuristic: srvctl only reads ``/proc`` and never
talks to libvirt, Docker or an AI daemon directly, so it works the same on a
bare-metal host, a KVM guest, or a box running Ollama.
"""

from __future__ import annotations

import os
from typing import Dict, Iterable, List, Optional, Tuple

from ..model import ProcInfo, Workload, WorkloadReport

# Process names are limited to 15 characters by the kernel, so include both
# the short name and distinctive command-line markers.
_VM_PREFIXES = ("qemu-system", "qemu-kvm", "qemu-x86_64", "qemu-aarch64")
_VM_NAMES = {
    "vmware-vmx",
    "vboxheadless",
    "virtualboxvm",
    "prl_vm_app",
    "firecracker",
    "cloud-hypervisor",
    "xen",
}
_VIRT_SERVICES = {
    "libvirtd",
    "virtqemud",
    "virtlogd",
    "virtlockd",
    "vboxsvc",
    "prl_disp_service",
}

_AI_NAMES = {
    "ollama",
    "llama-server",
    "llama-cli",
    "llama-bench",
    "llamafile",
    "koboldcpp",
    "localai",
    "vllm",
    "lmstudio",
    "lms",
    "jan",
    "gpt4all",
    "whisper",
    "faster-whisper",
    "comfyui",
    "litellm",
    "open-webui",
    "tabby",
    "mlx_lm",
    "llama_cpp",
    "llamacpp",
    "sglang",
    "lmdeploy",
    "exllama",
}
_AI_MARKERS = (
    "ollama",
    "llama.cpp",
    "llama-server",
    "llama_model",
    "vllm",
    "mlx_lm",
    "llama_cpp",
    "text-generation-inference",
    "text-generation-launcher",
    "text-generation-webui",
    "oobabooga",
    "koboldcpp",
    "llamafile",
    "sglang",
    "lmdeploy",
    "exllama",
    "--model-path",
    "--n-gpu-layers",
    "-ngl",
    "gguf",
    "torchrun",
)

_MODEL_FLAGS = ("--model", "--model-path", "--model_path", "--model-name", "-m")
_NAME_FLAGS = ("-name",)


def _tokens(cmd: str) -> List[str]:
    return cmd.split()


def _flag_value(tokens: List[str], flags: Iterable[str]) -> Optional[str]:
    """Return the value of ``--flag value`` or ``--flag=value``."""
    flags = tuple(flags)
    for index, token in enumerate(tokens):
        for flag in flags:
            if token == flag and index + 1 < len(tokens):
                return tokens[index + 1]
            if token.startswith(flag + "="):
                return token.split("=", 1)[1]
    return None


def _pretty_model(value: str) -> str:
    value = value.strip().strip("'\"")
    if not value:
        return ""
    if value.startswith("sha256-") or "/blobs/" in value:
        return ""
    name = os.path.basename(value.rstrip("/"))
    for suffix in (".gguf", ".bin", ".safetensors", ".pt", ".pth"):
        if name.lower().endswith(suffix):
            name = name[: -len(suffix)]
            break
    return name[:20]


def _vm_name(cmd: str, fallback: str) -> str:
    tokens = _tokens(cmd)
    value = _flag_value(tokens, _NAME_FLAGS)
    if value:
        value = value.split(",", 1)[0]
        if value.startswith("guest="):
            value = value.split("=", 1)[1]
        if value and value not in ("guest", "none"):
            return value[:24]
    return fallback[:24]


def _ai_label(proc: ProcInfo, haystack: str) -> str:
    if "ollama" in haystack:
        return "ollama"
    if "vllm" in haystack:
        return "vllm"
    if "kobold" in haystack:
        return "koboldcpp"
    if "llamafile" in haystack:
        return "llamafile"
    if "text-generation" in haystack:
        return "TGI"
    if "localai" in haystack:
        return "localai"
    if "sglang" in haystack:
        return "sglang"
    if "lmdeploy" in haystack:
        return "lmdeploy"
    if "exllama" in haystack:
        return "exllama"
    if "mlx_lm" in haystack:
        return "mlx_lm"
    if "llama_cpp" in haystack:
        return "llama.cpp"
    if "whisper" in haystack:
        return "whisper"
    if "llama" in haystack or "llama" in proc.name.lower():
        return "llama.cpp"
    return proc.name[:24] or "ai"


def _is_vm(proc: ProcInfo) -> bool:
    return proc.name.lower().startswith(_VM_PREFIXES) or proc.name.lower() in _VM_NAMES


def _is_ai(proc: ProcInfo, haystack: str) -> bool:
    return proc.name.lower() in _AI_NAMES or any(
        marker in haystack for marker in _AI_MARKERS
    )


def detect_workloads(procs: Iterable[ProcInfo]) -> WorkloadReport:
    """Group the process table into VM, AI and virtualization-service views."""
    report = WorkloadReport()
    groups: Dict[Tuple[str, str, str], Workload] = {}
    services: List[str] = []
    containers = 0

    for proc in procs:
        name = proc.name.lower()
        haystack = ("%s %s" % (proc.name, proc.cmd)).lower()

        if name in _VIRT_SERVICES:
            if proc.name not in services:
                services.append(proc.name)
            continue
        if name == "conmon":
            containers += 1
            continue

        if _is_vm(proc):
            label = _vm_name(proc.cmd, proc.name)
            key = ("vm", label, "")
            detail = "KVM" if "kvm" in haystack or "qemu" in name else "VM"
            workload = Workload(
                kind="vm",
                name=label,
                pid=proc.pid,
                cpu=proc.cpu,
                mem=proc.mem,
                rss=proc.rss,
                detail=detail,
            )
        elif _is_ai(proc, haystack):
            label = _ai_label(proc, haystack)
            model = _pretty_model(_flag_value(_tokens(proc.cmd), _MODEL_FLAGS) or "")
            key = ("ai", label, model)
            workload = Workload(
                kind="ai",
                name=label,
                pid=proc.pid,
                cpu=proc.cpu,
                mem=proc.mem,
                rss=proc.rss,
                detail=model,
            )
        else:
            continue

        existing = groups.get(key)
        if existing is None:
            groups[key] = workload
        else:
            existing.cpu += workload.cpu
            existing.mem += workload.mem
            existing.rss += workload.rss
            if existing.pid != workload.pid:
                existing.pid = min(existing.pid, workload.pid)

    ordering = lambda item: (-item.cpu, -item.rss, item.name.lower())
    report.vms = sorted((item for item in groups.values() if item.kind == "vm"), key=ordering)
    report.ai = sorted((item for item in groups.values() if item.kind == "ai"), key=ordering)
    report.virt_services = services[:6]
    report.containers = containers
    return report

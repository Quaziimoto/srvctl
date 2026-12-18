import unittest

from srvctl.collectors.workloads import detect_workloads
from srvctl.model import ProcInfo


def proc(pid, name, cmd="", cpu=0.0, rss=0, mem=0.0):
    return ProcInfo(pid=pid, name=name, cmd=cmd or name, cpu=cpu, rss=rss, mem=mem)


class WorkloadTests(unittest.TestCase):
    def test_qemu_guest_name_from_cmdline(self):
        report = detect_workloads(
            [
                proc(
                    101,
                    "qemu-system-x86",
                    "qemu-system-x86_64 -name guest=win11,debug-threads=on -m 8192",
                    cpu=37.5,
                    rss=4 * 1024 ** 3,
                )
            ]
        )
        self.assertEqual(len(report.vms), 1)
        self.assertEqual(report.vms[0].name, "win11")
        self.assertEqual(report.vms[0].kind, "vm")
        self.assertEqual(report.vms[0].cpu, 37.5)

    def test_ai_runtime_and_model(self):
        report = detect_workloads(
            [
                proc(201, "ollama", "ollama serve", cpu=2.0),
                proc(
                    202,
                    "llama-server",
                    "/usr/local/bin/llama-server -m /models/llama-3.2-3b.gguf --port 8080",
                    cpu=61.0,
                    rss=5 * 1024 ** 3,
                ),
            ]
        )
        self.assertEqual(len(report.ai), 2)
        llama = [item for item in report.ai if item.name == "llama.cpp"][0]
        self.assertEqual(llama.detail, "llama-3.2-3b")
        self.assertEqual(llama.kind, "ai")

    def test_daemons_and_containers_are_summarised(self):
        report = detect_workloads(
            [
                proc(1, "libvirtd"),
                proc(2, "conmon"),
                proc(3, "conmon"),
            ]
        )
        self.assertEqual(report.virt_services, ["libvirtd"])
        self.assertEqual(report.containers, 2)
        self.assertEqual(report.vms, [])
        self.assertEqual(report.ai, [])

    def test_unrelated_processes_are_ignored(self):
        report = detect_workloads([proc(1, "sshd"), proc(2, "nginx")])
        self.assertEqual(report.vms, [])
        self.assertEqual(report.ai, [])
        self.assertEqual(report.containers, 0)


if __name__ == "__main__":
    unittest.main()

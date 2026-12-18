import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run_install(tmp_path, *args):
    env = dict(os.environ, PREFIX=str(tmp_path / "usr"), ETC=str(tmp_path / "etc"),
               VARLIB=str(tmp_path / "var" / "srvctl"), SRVCTL_ALLOW_NONROOT="1")
    return subprocess.run(["sh", os.path.join(ROOT, "install.sh"), *args], env=env,
                          capture_output=True, text=True)


def test_install_wrapper_runs(tmp_path):
    result = run_install(tmp_path)
    assert result.returncode == 0, result.stderr
    wrapper = tmp_path / "usr" / "sbin" / "srvctl"
    out = subprocess.run([str(wrapper), "--version"], capture_output=True, text=True)
    assert out.stdout.strip() == "srvctl 0.1.0"
    assert (tmp_path / "usr" / "lib" / "srvctl" / "srvctl" / "cli.py").exists()
    assert (tmp_path / "var" / "srvctl").is_dir()
    assert "[thresholds]" in (tmp_path / "etc" / "srvctl.conf").read_text()


def test_reinstall_keeps_edited_config(tmp_path):
    run_install(tmp_path)
    conf = tmp_path / "etc" / "srvctl.conf"
    conf.write_text("[thresholds]\ndisk_warn = 70\n")
    assert run_install(tmp_path).returncode == 0
    assert conf.read_text() == "[thresholds]\ndisk_warn = 70\n"


def test_uninstall_keeps_config_and_history(tmp_path):
    run_install(tmp_path)
    (tmp_path / "var" / "srvctl" / "history.jsonl").write_text("{}\n")
    assert run_install(tmp_path, "--uninstall").returncode == 0
    assert not (tmp_path / "usr" / "sbin" / "srvctl").exists()
    assert not (tmp_path / "usr" / "lib" / "srvctl").exists()
    assert (tmp_path / "etc" / "srvctl.conf").exists()
    assert (tmp_path / "var" / "srvctl" / "history.jsonl").exists()


def test_refuses_without_root_by_default(tmp_path):
    if os.geteuid() == 0:
        return
    env = dict(os.environ)
    env.pop("SRVCTL_ALLOW_NONROOT", None)
    result = subprocess.run(["sh", os.path.join(ROOT, "install.sh")], env=env, capture_output=True, text=True)
    assert result.returncode != 0
    assert "run as root" in result.stderr

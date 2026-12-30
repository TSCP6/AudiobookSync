"""Install only the selected backend into an isolated environment."""
import argparse
from pathlib import Path
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parent
DATA = ROOT / ".local"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("backend", nargs="?", choices=["cpu", "gpu"])
    parser.add_argument("--check", action="store_true", help="安装 EPUBCheck，需要 Java 17")
    args = parser.parse_args()
    if sys.version_info[:2] != (3, 13) or sys.maxsize <= 2**32 or sys.platform != "win32":
        raise SystemExit("请安装 Windows 64 位 Python 3.13，包含 Tk 和 pip。")
    if not args.backend:
        print("首次安装需要联网。已校验的模型可复用。\n1  CPU（推荐，节省磁盘）\n2  NVIDIA GPU（另需数 GB 空间）\n其他键退出")
        args.backend = {"1":"cpu", "2":"gpu"}.get(input("选择版本 > ").strip())
        if not args.backend:
            raise SystemExit(1)
        args.check = input("附加 EPUBCheck 结构校验工具？需 Java 17 [y/N] ").lower() == "y"
    env = DATA / args.backend
    exe = env / "Scripts/python.exe"
    if not exe.exists():
        print("创建独立 Python 环境…", flush=True)
        venv.create(env, with_pip=True)
    def run(*argv):
        subprocess.run([str(exe), "-X", "utf8", *argv], cwd=ROOT, check=True)
    extra = ["epubcheck==5.4.0"] if args.check else []
    run("-m", "pip", "install", "--no-cache-dir", "--disable-pip-version-check",
        "--only-binary=:all:", "-r", f"requirements-{args.backend}.txt", *extra)
    run("app/prepare.py", args.backend)
    run("app/gui.py", "--self-test")
    marker = DATA / (args.backend + ".ready")
    marker.touch()
    (DATA / "backend.txt").write_text(args.backend, encoding="ascii")
    print("安装成功。请双击 start.cmd。")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"安装未完成（{exc.returncode}），请检查上方错误后重新运行 install.cmd。")

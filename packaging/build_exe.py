"""EFKPulse tek dosya EXE derleyicisi (exe_olustur.bat tarafindan cagrilir).

PyInstaller, exe'ye manifest/surum kaynaklarini yazmadan once mevcut kaynaklari
pywin32-ctypes uzerinden numaralandirir. Bazi Windows kurulumlarinda bu adim
"WinError 998" ile duser. Mevcut kaynaklari bos kabul ederek bu adimi atlariz;
manifest ve surum bilgisi yine sifirdan yazilir.
"""
import os
import shutil
import sys
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    os.chdir(root)

    import PyInstaller.utils.win32.winresource as winresource

    winresource.win32api.EnumResourceTypes = lambda *_args, **_kwargs: []

    from PyInstaller.__main__ import run

    dist = root / "dist"
    work = root / "build"
    shutil.rmtree(work, ignore_errors=True)
    args = [
        "--noconfirm",
        "--clean",
        "--distpath", str(dist),
        "--workpath", str(work),
        str(root / "EFKPulse.spec"),
    ]
    try:
        run(args)
    except SystemExit as exc:
        return int(exc.code or 0)
    except Exception as exc:
        print(f"[EFKPulse] Derleme hatasi: {exc}")
        return 1
    return 0 if (dist / "EFKPulse.exe").is_file() else 1


if __name__ == "__main__":
    sys.exit(main())

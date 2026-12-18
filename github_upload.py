"""Publish only a release manifest to CamViewer; preserve remote history."""
import json
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import tempfile

REMOTE = "https://github.com/ecoskan90/CamViewer.git"
BRANCH = "main"
BASE_BRANCH = "main"


def git(*args, cwd=None, capture=False):
    return subprocess.run(["git", *args], cwd=cwd, check=True,
                          stdout=subprocess.PIPE if capture else None).stdout


def manifest(source):
    m = json.loads((source / "GITHUB_RELEASE_MANIFEST.json").read_text(encoding="utf-8"))
    files = m["files"]
    if len(files) != len(set(files)) or not {"server.py", "static/js/app.js", "GITHUB_YUKLE.bat", "github_upload.py", "GITHUB_RELEASE_MANIFEST.json"}.issubset(files):
        raise ValueError("Eksik veya gecersiz surum manifesti.")
    for name in files:
        p = PurePosixPath(name)
        if p.is_absolute() or str(p) != name or any(x in ("..", ".git") for x in p.parts) or "\\" in name or ":" in name:
            raise ValueError("Gecersiz dosya yolu: " + name)
        f = source / name
        if not f.is_file() or f.resolve() != f.absolute() or source.resolve() not in f.resolve().parents:
            raise ValueError("Dosya eksik veya sembolik baglanti: " + name)
    return m


def publish(source, remote=REMOTE, confirm=None):
    source = Path(source).resolve()
    m = manifest(source)
    print("ARDENIX - GitHub Yukleme | " + m["version"], flush=True)
    print("Hedef: " + remote + " / " + BRANCH, flush=True)
    print("UYARI: Depo gorunurlugunu GitHub Settings ekranindan kontrol edin. Private yapilmadiysa kaynaklar herkese acik olabilir.", flush=True)
    with tempfile.TemporaryDirectory(prefix="ardenix-github-") as tmp:
        repo = Path(tmp) / "CamViewer"
        # Work only in a fresh clone; never alter the user's extracted release.
        check = subprocess.run(["git", "ls-remote", "--exit-code", "--heads", remote, "refs/heads/" + BRANCH], stdout=subprocess.PIPE)
        if check.returncode not in (0, 2):
            raise RuntimeError("Uzak dal kontrolu basarisiz; yukleme durduruldu.")
        git("clone", "--single-branch", "--branch", BRANCH if check.returncode == 0 else BASE_BRANCH, "--config", "core.autocrlf=false", "--", remote, str(repo))
        if check.returncode == 2:
            git("checkout", "-b", BRANCH, cwd=repo)
        # A release is an exact snapshot. Removals only occur in the temporary clone.
        git("rm", "-r", "--quiet", "--ignore-unmatch", "--", ".", cwd=repo)
        for name in m["files"]:
            target = repo / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / name, target)
        git("add", "-A", "--", ".", cwd=repo)
        staged = set(git("ls-files", "-z", cwd=repo, capture=True).decode("utf-8").strip("\0").split("\0"))
        if staged != set(m["files"]):
            raise RuntimeError("Manifest ile Git dosya listesi uyusmuyor; yukleme durduruldu.")
        if not git("diff", "--cached", "--name-only", cwd=repo, capture=True):
            print("Bu surum zaten yuklu. Degisiklik yok.")
            return "unchanged"
        print("\nYeni surum degisiklikleri (eski dosyalar Git gecmisinde kalir):", flush=True)
        git("--no-pager", "diff", "--cached", "--stat", cwd=repo)
        if confirm is None:
            confirm = lambda: input("\n" + BRANCH + " dalini bu surumle guncellemek icin E yazin: ").strip().upper() == "E"
        if not confirm():
            print("Iptal edildi. Uzak depo degismedi.")
            return "cancelled"
        git("commit", "-m", "Ardenix Gerber Viewer " + m["version"], cwd=repo)
        # Normal fast-forward push; a concurrent remote change causes rejection.
        git("push", "origin", "HEAD:refs/heads/" + BRANCH, cwd=repo)
        print("\nBASARILI: " + m["version"] + " GitHub " + BRANCH + " dalina yuklendi.")
        print("https://github.com/ecoskan90/CamViewer")
        return "published"


if __name__ == "__main__":
    try:
        publish(Path(__file__).parent)
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.CalledProcessError, EOFError) as exc:
        print("\nHATA: " + str(exc))
        print("GitHub yetkisi, internet, Git kullanici adi/e-posta ayarlari ve hedef dali kontrol edin.")
        print("Zorla push yapilmaz. Gerekirse tekrar calistirin.")
        raise SystemExit(1)

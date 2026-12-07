"""테스트 공통 준비: 실제 .env·홈 폴더를 건드리지 않도록 격리한다."""
import importlib
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "client"))
sys.path.insert(0, str(ROOT / "scripts"))

_TMP = tempfile.mkdtemp(prefix="asb-test-")
os.environ["ASB_HOME"] = _TMP
os.environ["ASB_ENV_FILE"] = str(Path(_TMP) / "none.env")  # 존재하지 않는 파일 → 실제 .env 무시
os.environ["ASB_TIMEZONE"] = "Asia/Seoul"
for k in list(os.environ):
    if k.startswith("ASB_") and k not in ("ASB_HOME", "ASB_ENV_FILE", "ASB_TIMEZONE"):
        del os.environ[k]

import asb  # noqa: E402

asb._ENV = {}  # 테스트 중에는 .env 를 읽지 않는다


def reload_asb():
    importlib.reload(asb)
    asb._ENV = {}
    return asb


class EnvPatch:
    """with EnvPatch(ASB_OWNER_IDS="telegram:1"): ..."""

    def __init__(self, **kv):
        self.kv, self.old = kv, {}

    def __enter__(self):
        for k, v in self.kv.items():
            self.old[k] = os.environ.get(k)
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        return self

    def __exit__(self, *a):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

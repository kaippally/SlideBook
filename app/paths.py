import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
COMPILED = getattr(sys, 'frozen', False)

# Bundled, read-only assets travel inside the exe (PyInstaller unpacks them to _MEIPASS);
# everything the operator makes lives beside the exe so it survives a rebuild.
if COMPILED:
    BASE = Path(sys.executable).resolve().parent
    DIST = Path(sys._MEIPASS) / 'dist'
else:
    BASE = HERE.parent
    DIST = BASE / 'web' / 'dist'

DATA = BASE / 'data'
MEDIA = DATA / 'media'
FONTS = BASE / 'fonts' if (BASE / 'fonts').exists() else HERE / 'fonts'
TOOLS = BASE / 'tools'
SFX = BASE / 'sfx'
# The one help file, shared with StudioMate's Telegram Mini App. Beside the exe so an edit needs no rebuild.
HELP = BASE / 'HELP.md'
# The Kaipps Cafe logo every report carries at the top.
LOGO = BASE / 'branding' / 'KaippsCafe.svg'
# The same logo as a transparent PNG (rendered once from the SVG): the watermark on every report short.
LOGO_PNG = BASE / 'branding' / 'KaippsCafe.png'
USER_SFX = DATA / 'sfx'
# The face detector the report shorts frame the speaker with. Beside the exe, like branding/.
MODELS = BASE / 'models'
# StudioMate's outro library and music folder: the report shorts pick their outro and score from these.
STUDIOMATE = Path(r'C:\KC_Assets\StudioMate')
SHORT_ASSETS = DATA / 'short-assets'
# The reports' project folders (the K-Ai-Repo checkout StudioMate publishes from): each report short is kept there too.
REPORTS_REPO = Path(r'C:\KC_Assets\K-Ai-Repo')
DB_FILE = DATA / 'slidebook.db'
PORT = 8780

for d in (DATA, MEDIA / 'images', MEDIA / 'audio', DATA / 'work', USER_SFX):
    d.mkdir(parents=True, exist_ok=True)


def tool(name: str) -> str:
    """A bundled tool beside the exe if present, else whatever is on PATH."""
    p = TOOLS / f'{name}.exe'
    return str(p) if p.exists() else name

"""Location and setup of the user's treasury (~/.engram, or $ENGRAM_HOME)."""
import os
import tomllib

DEFAULTS = {"mode": "auto", "daily_cap": 5, "weekly_limit_percent": 70, "model": "sonnet", "ignore": []}
MODES = ("auto", "manual")

CONFIG_TEMPLATE = """\
# engram configuration. See the README for details.

# auto: distil gated sessions in the background, up to daily_cap per day.
# manual: queue sessions for free; distil only in /engram:review.
mode = "auto"
daily_cap = 5

# In auto mode, stop distilling in the background once this share (percent) of your weekly Claude Code usage
# is used, so the rest stays for your own work. 100 turns the check off. /engram:review still works.
weekly_limit_percent = 70

# Model used for distillation.
model = "sonnet"

# Projects (directory names) or path globs that must never be distilled.
ignore = []
"""


def root() -> str:
    return os.path.abspath(os.path.expanduser(os.environ.get("ENGRAM_HOME") or "~/.engram"))


def cards_dir() -> str:
    return os.path.join(root(), "cards")


def inbox_dir() -> str:
    return os.path.join(root(), "inbox")


def init() -> list[str]:
    """Create the treasury layout if missing. Returns the paths it created."""
    created = []
    for d in (root(), cards_dir(), inbox_dir()):
        if not os.path.isdir(d):
            os.makedirs(d)
            created.append(d)
    cfg = os.path.join(root(), "config.toml")
    try:
        with open(cfg, "x", encoding="utf-8") as f:
            f.write(CONFIG_TEMPLATE)
        created.append(cfg)
    except FileExistsError:
        pass
    return created


def load_config() -> dict:
    """Defaults overlaid with config.toml. Bad or missing values fall back to defaults."""
    cfg = dict(DEFAULTS)
    try:
        with open(os.path.join(root(), "config.toml"), "rb") as f:
            data = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        return cfg
    if data.get("mode") in MODES:
        cfg["mode"] = data["mode"]
    if isinstance(data.get("daily_cap"), int) and data["daily_cap"] >= 0:
        cfg["daily_cap"] = data["daily_cap"]
    wl = data.get("weekly_limit_percent")
    if isinstance(wl, int) and not isinstance(wl, bool) and 0 <= wl <= 100:
        cfg["weekly_limit_percent"] = wl
    if isinstance(data.get("model"), str) and data["model"].strip():
        cfg["model"] = data["model"].strip()
    if isinstance(data.get("ignore"), list):
        cfg["ignore"] = [str(x) for x in data["ignore"]]
    return cfg

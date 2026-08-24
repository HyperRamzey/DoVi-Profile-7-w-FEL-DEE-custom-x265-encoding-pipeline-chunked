f"This script requires python version 3.6 or higher."  # noqa: F541 -- deliberate py<3.6 SyntaxError sentinel
# ruff: noqa: E402 -- imports must follow the version sentinel + module docstring
"""
encode_dvmezz_to_dv7_custom_x265.py
DoVi-Profile-7-w-FEL-DEE-custom-x265-encoding-pipeline-chunked © 2026 by HyperRamzey is licensed under CC BY-NC-SA 4.0

Dolby Vision Profile 7 (BL+EL+RPU / "dvhe.07.06") authoring pipeline that
replaces DEE's *built-in* x265 (dee_video_encoder.exe) with an EXTERNAL x265
binary -- e.g. StaxRip's x265-Mod-by-Patman -- driven with a single, fixed,
hand-tuned command line for BOTH the base layer (BL) and enhancement layer
(EL).

Why this exists: dee_video_encoder.exe's `--encoder hevc=x265:...` value is
DEE's own statically-linked x265 build, addressed through DEE's internal
colon-delimited parameter names (max_bframes=, psy_rd=, cbqpoffs=, ...) --
NOT a path to an external .exe. There is no supported way to make that
wrapper shell out to a different x265 binary. To actually use your patman
build, you drive DEE's individual stage binaries directly and do the two
HEVC encodes yourself, exactly as this script does.

Stage order (mirrors the Dolby reference workflow in
xml_templates/dv_profile_7/script/dv_profile_7_workflow.py):

  1. dee_dv_cm        raw BL yuv420p10le (3840x2160) + HDR static-metadata .txt
  2. <external x265>  encode raw BL yuv -> BL.hevc            (patman, CRF)
  3. ffmpeg           decode BL.hevc back to raw yuv420p10le (EL reference;
                       the reference workflow also decodes the raw BL encode)
  4. dee_dv7_preproc  raw EL yuv420p10le (1920x1080) + RPU, computed against
                       the REAL decoded BL from step 3 (not a theoretical one)
  5. <external x265>  encode raw EL yuv -> EL.hevc            (patman, CRF)
  6. dee_dv_vesmux    mux EL + RPU -> enhancement-layer VES (reference order:
                       the BL is NOT muxed here)
  7. dee_dv_postproc  dv-profile=7, the reference's single dv_md_postproc pass:
                       input = EL VES, input-bl = BL.hevc -> post-processed
                       EL VES + post-processed BL (title-wide MaxCLL/L6 baked in)
  8. dee_dv_vesmux    interleave the postproc'd BL + EL + RPU into the FINAL
                       combined dual-layer Profile-7 elementary stream
                       (BL 2160p + EL 1080p + RPU, "dvhe.07.xx BL+EL+RPU") --
                       the MKV/MP4-ready deliverable, same layout as a studio
                       UHD-BD remux. The RPU is re-extracted from the
                       postproc'd EL VES in pure python (split_el_rpu) because
                       vesmux requires --input-rpu as a separate file.

Steps 1/3/4/6/7/8 call DEE binaries exactly as the reference workflow does.
Steps 2/5 shell out directly to your x265 binary with your exact flags.

Requirements:
  - Run from DEE/python_scripts/ (needs the `common` package: cli.py,
    app_cmd.py, dv_workflow.py, dv_transcoder.py, filectrl.py, globals.py,
    mediainfo.py, misc.py, processctrl.py).
  - ffmpeg on PATH or pointed to via --ffmpeg.
  - Your x265 binary (e.g. StaxRip's x265-Mod-by-Patman x265.exe) pointed to
    via --x265.
  - numpy (MaxCLL/MaxFALL measurement).

  Unlike the Dolby reference templates, which restrict frame_rate to a fixed
  <=60 fps list, any MediaInfo-reported fps is accepted here and drives the
  vpy timing + x265 keyint/lookahead (GOP = ceil(fps)). Intended/tested for
  the usual mezzanine rates (23.976-60).

NOTES / things worth checking against your own DV ES Verifier before you
trust a batch run on this:
  - Steps 2/5 no longer hand x265 the raw yuv file directly. A tiny
    VapourSynth wrapper (.vpy) is generated per layer, per encode
    (write_vpy_source()) that loads the raw yuv420p10le and runs it through
    clip.resize.Point(format=vs.YUV420P10, ...) purely to force-tag
    top_left chroma siting + BT.2020nc/ST.2084/limited-range metadata onto
    the clip before x265 reads it via its built-in --reader-options
    library=<VSScript.dll> vpy support. ASSUMES the 'raws' (vsrawsource)
    plugin is present in your VapourSynth Plugins64 folder for
    core.raws.Source() -- if your StaxRip VapourSynth environment uses a
    different raw-YUV source plugin/function name, edit that one call in
    write_vpy_source() to match.
  - All temp intermediates (raw yuv, the generated .vpy scripts, the raw
    BL/EL .hevc encodes, the muxed stream) now default to G:\\dv_temp
    instead of the DEE install dir, since raw 4K/1080p 10-bit yuv gets
    large fast. Override with --temp-dir if you want them elsewhere.
  - Interrupted runs are resumable. Chunked runs checkpoint their progress to
    resume_state.json inside their tmp_* work dir after every completed stage,
    and a failed/killed run's work dir is preserved instead of deleted. At the
    next interactive start the script detects the leftover checkpoint and asks
    whether to [C]lear the temp dir (previous behavior) or [R]esume: the chunk
    plan is recomputed from the provided input, validated against the
    checkpoint (same file/size/frame window/chunking), and every chunk whose
    encoded artifacts survived is reused instead of re-encoded. Single-shot
    (non-chunked) runs have no checkpoints and always start from scratch.
    During a chunked run, press Shift+P to pause: the script finishes the
    stage in flight, checkpoints at the next chunk boundary, and exits cleanly
    with the work dir preserved (never kills an encoder mid-chunk). Shift+C
    stops fully and closes immediately instead: the in-flight encoder is
    killed and its chunk re-encodes on resume, but every completed chunk was
    already checkpointed and stays reusable.

FRAME-COUNT INVARIANT (critical for BL/EL alignment):
  - The base layer (BL) and enhancement layer (EL) MUST carry exactly the same
    number of frames, or playback (JRVR/mpv) drops every unpaired EL frame --
    the symptom is `Dropped unpaired EL/BL frame` in the JRiver log.
  - To prevent this, the EL's frame count is NEVER derived from MediaInfo's
    `FrameCount - start` nor from `--duration`. `stage_el_raw_rpu()` measures
    the decoded BL raw's real size on disk (measured_frame_count) and passes that
    plus `streaming=1` to `dee_dv7_preproc`'s `input-bl-format` so the EL is
    locked to the same count as the BL.
  - `streaming=1` is REQUIRED: without it, dee_dv7_preproc ignores the
    `frame_count` field ("Frame count option is applicable only for streaming").
  - Any remaining mismatch is treated as fatal: raw-size asserts raise, the final
    frame-count probe aborts and preserves the artifact, and `stage_vesmux_interleave`
    verifies `n_rpu == BL frame count` before authoring the dual-layer stream.

STRUCTURE-PARITY INVARIANT (equal counts are not enough -- see also the
STRUCTURE PARITY note above COMMON_X265_FLAGS):
  - vesmux pairs BL/EL pictures BY STREAM ORDER. If the two independent x265
    encodes pick different adaptive B/P layouts anywhere, decode orders diverge
    and mispaired EL pictures surface as the SAME "Dropped unpaired BL/EL
    frame" symptom -- with equal total counts, at mid-GOP positions, in bursts
    (HeadingOut_DV7: 249 frames / 52 runs, 1:1 with the player log).
  - Prevention: --b-adapt 0 makes both layers emit a fixed, content-independent
    I/PBBB..P layout (with --no-open-gop + scenecut 0 + keyint=min-keyint=GOP).
  - Enforcement: verify_structure_parity() compares both encodes' per-picture
    slice-type sequences after every dual encode (chunked and single-shot) and
    aborts on any divergence.
"""

import contextlib
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

try:
    import colorama

    colorama.just_fix_windows_console()
    _HAS_COLOR = True
except ImportError:
    _HAS_COLOR = False

try:
    import msvcrt

    _HAS_MSVCRT = True
except ImportError:
    msvcrt = None
    _HAS_MSVCRT = False

try:
    import numpy as np

    _HAS_NUMPY = True
except ImportError:
    # Placeholder so module import (and --help) still work without numpy;
    # main() exits with a clear install hint before any measurement runs.
    # cast() keeps the type checker happy about np.<attr> usages that are
    # gated behind _HAS_NUMPY at runtime.
    from types import ModuleType
    from typing import cast

    np = cast(ModuleType, None)
    _HAS_NUMPY = False

import common.app_cmd as cmd
import common.dv_workflow as dv
import common.mediainfo as mediainfo
from common.cli import Cli
from common.filectrl import FileCtrl
from common.globals import fc, log, set_file_ctrl, set_logger, set_multiproc
from common.misc import check_extention, decorate
from common.processctrl import Logger, MultiProcess, call, call_sanity_check

BL_RESOLUTION = "3840x2160"
EL_RESOLUTION = "1920x1080"

# -----------------------------------------------------------------------
# x265 tuning split into common (both layers) + BL-specific + EL-specific.
# The Dolby reference XML templates use separate parameter sets for BL vs EL;
# the EL must not carry HDR10 static-metadata SEIs (MasterDisplay/MaxCLL) --
# those are only valid on the BL for backward-compatible HDR10 playback.
#
# Reference-parity audit (xml_templates/dv_profile_7/encode_to_hevc/*/x265/):
# MATCHES the reference XML exactly: preset slower, --no-open-gop, scenecut
# 0/bias 0, bframes 3, keyint/min-keyint/lookahead = GOP (=1s of video),
# cbqpoffs/crqpoffs -5/-5 (BL) vs 0/0 (EL), level 5.1, main10, no info SEI.
# DELIBERATE DEVIATIONS from the reference XML (do not "fix" casually):
#   - CRF 14 replaces the reference's 2-pass ABR (85000/14000 kbps).
#   - frame-threads 3 + WPP vs reference 1/false (~15-20% fps, user constraint).
#   - qg-size 8 vs reference 32 (much slower; finer AQ granularity).
#   - psy-rd 1.5 vs reference 5.0.
#   - nr-inter/intra only with --nr; reference always sets 400/100.
#   - --b-adapt 0 (see STRUCTURE PARITY below; reference relies on DEE's
#     encoder emitting identical structures for both layers).
#   - BL-only HDR10/MasterDisplay/MaxCLL SEIs; the reference XML sets none
#     (DEE injects metadata via RPU/postproc instead).
# -----------------------------------------------------------------------
# STRUCTURE PARITY (why --b-adapt 0 is load-bearing):
#   dee_dv_vesmux interleaves the dual-layer stream BY STREAM ORDER -- the
#   k-th BL picture in the BL bitstream is paired with the k-th EL picture
#   in the EL bitstream (and the k-th RPU). x265's default adaptive B
#   decision (--b-adapt 2) is CONTENT-dependent, so two independent encodes
#   of related-but-different content (2160p BL vs 1080p EL) pick different
#   B/P layouts at scattered positions; their DECODE orders then disagree
#   even though display order and frame counts match. Each mismatched
#   position ships the wrong EL picture under a BL AU's PTS, which players
#   report as "Dropped unpaired BL/EL frame" (measured on HeadingOut_DV7:
#   249 mismatched frames in 52 runs, a 100% 1:1 match with every burst in
#   the JRiver playback log). --b-adapt 0 fixes the GOP layout to
#   I/PBBB..P regardless of content; together with --no-open-gop, scenecut
#   0/bias 0 and keyint=min-keyint=GOP this makes the frame structure fully
#   deterministic and IDENTICAL for both layers. Cost: a few % compression
#   efficiency. Do not remove unless you also stop vesmux from order-based
#   pairing. verify_structure_parity() enforces this after every dual encode.
# -----------------------------------------------------------------------
COMMON_X265_FLAGS = [
    "--crf",
    "14",
    "--input-depth",
    "10",
    "--input-csp",
    "i420",
    "--preset",
    "slower",
    "--output-depth",
    "10",
    "--profile",
    "main10",
    "--level-idc",
    "5.1",
    "--high-tier",
    "--splitrd-skip",
    "--tskip",
    "--max-merge",
    "5",
    "--subme",
    "6",
    "--hme",
    "--hme-search",
    "umh",
    "--no-open-gop",
    "--scenecut",
    "0",
    "--scenecut-bias",
    "0",
    # STRUCTURE PARITY: see the block above COMMON_X265_FLAGS. Content-dependent
    # B-placement desyncs BL/EL decode order under vesmux's stream-order pairing.
    "--b-adapt",
    "0",
    # fades intentionally omitted (DEE default disabled; fade IDR breaks BL/EL GOP sync)
    # SPEED: frame-threads 3 / wpp enabled retained per user constraint; DEE uses 1/false but would cost ~15-20% fps
    "--aq-mode",
    "4",
    "--qg-size",
    "8",
    "--qblur",
    "0",
    "--range",
    "limited",
    "--colorprim",
    "bt2020",
    "--transfer",
    "smpte2084",
    "--colormatrix",
    "bt2020nc",
    "--chromaloc",
    "2",
    "--no-info",
    "--frame-threads",
    "3",
    "--repeat-headers",
    "--hrd",
    "--aud",
    "--log-level",
    "4",
    "--log-file-level",
    "3",
]

# Profile-specific x265 tuning (appended after COMMON_X265_FLAGS in build_x265_cmd).
PROFILE_X265_FLAGS = {
    "animation": [
        "--limit-tu",
        "1",
        "--rd",
        "6",
        "--psy-rd",
        "1.5",
        "--rdoq-level",
        "2",
        "--psy-rdoq",
        "1.2",
        "--no-strong-intra-smoothing",
        "--no-sao",
        "--bframes",
        "3",
        "--aq-strength",
        "0.7",
        "--deblock",
        "0:0",
        "--no-amp",
    ],
    "live": [
        "--limit-tu",
        "1",
        "--rd",
        "6",
        "--psy-rd",
        "1.5",
        "--rdoq-level",
        "1",
        "--psy-rdoq",
        "1.2",
        "--bframes",
        "3",
        "--aq-strength",
        "0.85",
        "--deblock",
        "0:0",
    ],
}

# -----------------------------------------------------------------------
# BL-specific flags
# -----------------------------------------------------------------------
FIXED_X265_BL_FLAGS = [
    "--hdr10",
    "--hdr10-opt",
    "--max-luma",
    "1023",
    "--cbqpoffs",
    "-5",
    "--crqpoffs",
    "-5",
]

# EL-specific flags
FIXED_X265_EL_FLAGS = [
    "--cbqpoffs",
    "0",
    "--crqpoffs",
    "0",
]


def get_gop_size(frame_rate):
    return math.ceil(frame_rate)


def max_scene_frames(gop_size):
    max_frames = gop_size * 2
    if max_frames > 255:
        max_frames = min(gop_size, 255)
    return max_frames


_PQ_M1 = 2610 / 16384.0
_PQ_M2 = 2523 / 4096.0 * 128
_PQ_C1 = 3424 / 4096.0
_PQ_C2 = 2413 / 4096.0 * 32
_PQ_C3 = 2392 / 4096.0 * 32


class ColorLogger(Logger):
    _RED = "\033[91m"
    _YELLOW = "\033[93m"
    _CYAN = "\033[96m"
    _RESET = "\033[0m"

    def error(self, msg, throw=True):
        err_msg = "ERROR: " + msg
        print(f"{self._RED}{err_msg}{self._RESET}" if _HAS_COLOR else err_msg)
        self.errors.put(err_msg)
        if throw:
            raise RuntimeError

    def warning(self, msg):
        warn_msg = "WARNING: " + msg
        print(f"{self._YELLOW}{warn_msg}{self._RESET}" if _HAS_COLOR else warn_msg)
        self.warnings.put(warn_msg)

    def info(self, msg):
        print(f"{self._CYAN}{msg}{self._RESET}" if _HAS_COLOR else msg)
        self.infos.put(msg)


def target_nits_to_max_luminance_units(target_nits):
    return int(target_nits * 10000)


def force_master_display_luminance(master_display, target_nits=1000):
    max_units = target_nits_to_max_luminance_units(target_nits)
    forced = re.sub(
        r"L\s*\(\s*(\d+)\s*,\s*(\d+)\s*\)",
        rf"L({max_units},\2)",
        master_display,
    )

    if forced != master_display:
        log().info(
            f"Forced master-display max luminance to {max_units} "
            f'(0.0001 cd/m² units = {target_nits} nits): "{forced}"'
        )

    return forced


CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "dv7_encode_config.json"
)

# Options persisted to / restored from the config JSON. Deliberately CLI-only
# (excluded): the store_false toggles debug/auto_chunk/clean_temp have no
# positive counterparts, so a persisted False could never be flipped back
# without hand-editing this file.
CONFIG_KEYS = [
    "x265",
    "vs_lib",
    "raws_plugin",
    "ffmpeg",
    "input_format",
    "use_case",
    "chunk",
    "target_chunk_frames",
    "metadata_offset",
    "vbv_maxrate",
    "vbv_bufsize",
    "el_vbv_maxrate",
    "el_vbv_bufsize",
    "nr",
    "profile",
]


def explicit_cli_dests(parser):
    """Dests of options the user actually typed on this command line, so a loaded
    config never overrides an explicit argument. Handles --opt value, --opt=value,
    and unambiguous prefix abbreviations (argparse rejects ambiguous ones, so any
    prefix that survives parsing resolves to exactly one option)."""
    explicit = set()
    for action in parser._actions:
        for opt in action.option_strings:
            for arg in sys.argv[1:]:
                if (
                    arg == opt
                    or arg.startswith(opt + "=")
                    or (arg.startswith("--") and len(arg) > 2 and opt.startswith(arg))
                ):
                    explicit.add(action.dest)
                    break
    return explicit


def load_config_if_confirmed(cli_instance):
    """If a saved config exists, ask whether to apply it (stdin must be a tty --
    non-interactive/batch runs skip the prompt and use CLI args + defaults as-is).
    Applied values fill only options NOT explicitly passed on the command line."""
    if not os.path.isfile(CONFIG_PATH):
        return
    if not sys.stdin.isatty():
        print(
            f"Saved config found at {CONFIG_PATH} (non-interactive run: ignoring; "
            f"pass options explicitly or run interactively to load it)."
        )
        return
    answer = (
        input(
            f"Saved config found: {CONFIG_PATH}\nApply it for options not given "
            f"on the command line? [Y/n] "
        )
        .strip()
        .lower()
    )
    if answer == "n":
        print("Config skipped; using command-line arguments and built-in defaults.")
        return
    try:
        with open(CONFIG_PATH) as f:
            saved = json.load(f)
    except (OSError, ValueError) as e:
        print(
            f"WARNING: could not read config {CONFIG_PATH}: {e}; continuing without it."
        )
        return
    explicit = explicit_cli_dests(cli_instance.parser)
    applied = []
    for key in CONFIG_KEYS:
        if key in saved and key not in explicit:
            setattr(cli_instance, key, saved[key])
            applied.append(key)
    if applied:
        print(f"Applied {len(applied)} option(s) from config: {', '.join(applied)}")
    # Remember what the config supplied so interactive prompts (prompt_profile)
    # treat these like explicit CLI values instead of clobbering them.
    cli_instance.config_applied = applied


def save_config(cli_instance):
    """Persist the effective tuning options so the next run can restore them."""
    settings = {key: getattr(cli_instance, key, None) for key in CONFIG_KEYS}
    # cli.chunk is mutated in-place by auto-chunking/test mode; persisting that
    # derived value would silently pin every future run to explicit chunking.
    if "chunk" not in explicit_cli_dests(cli_instance.parser):
        settings.pop("chunk", None)
    try:
        with open(CONFIG_PATH, "w") as f:
            json.dump(settings, f, indent=2)
        print(f"Saved settings to {CONFIG_PATH}")
    except OSError as e:
        print(f"WARNING: could not save config {CONFIG_PATH}: {e}")


# -----------------------------------------------------------------------
# Resume support. Chunked runs checkpoint their progress to RESUME_STATE_NAME
# inside their tmp_* work dir after every completed stage; a failed run's work
# dir is preserved (see ResumableFileCtrl) so the next start can offer to
# resume instead of clearing the temp dir and re-encoding everything.
# -----------------------------------------------------------------------
RESUME_STATE_NAME = "resume_state.json"
# v3: --b-adapt 0 changed the encoded frame structure (adaptive -> fixed GOP
# layout). Checkpoints written by v2 hold artifacts from the old adaptive-B
# encodes; resuming with them would mix structurally incompatible chunks into
# one stream. Bumping the version makes find_resume_checkpoint() ignore those
# checkpoints so the next run starts fresh.
RESUME_STATE_VERSION = 3


class ResumableFileCtrl(FileCtrl):
    """FileCtrl that (a) can adopt an interrupted run's existing tmp_* work dir
    instead of always mkdtemp-ing a fresh one, and (b) preserves the work dir
    when the run dies mid-flight -- but ONLY if a resume checkpoint exists
    inside it (chunked runs write one; single-shot runs don't, so their
    multi-TB raw intermediates are still cleaned up on failure exactly as
    before). The dir is removed on interpreter exit only once
    mark_run_complete() has been called; --keep-temp still wins either way."""

    def __init__(self, temp_dir, keep_temp=False, resume_dir=None):
        if resume_dir is None:
            super().__init__(temp_dir, keep_temp)
        else:
            # Adopt the interrupted run's work dir: mirror FileCtrl.__init__
            # minus the mkdtemp, so all get_temp_file()/register_temp_file()
            # names resolve to the previous run's artifacts.
            self.temp_dir = resume_dir
            self.uuid = uuid.uuid4().hex[:16]
            self.keep_temp = keep_temp
            self.files_to_check = []
        self.run_complete = False

    def mark_run_complete(self):
        self.run_complete = True

    def remove_temp(self):
        if not self.run_complete and os.path.isfile(
            os.path.join(self.temp_dir, RESUME_STATE_NAME)
        ):
            # Runs from FileCtrl.__del__ during interpreter teardown too, where
            # the logger global may already be gone -- never let that mask the
            # preserve decision.
            with contextlib.suppress(Exception):
                log().info(
                    f"Run did not complete; preserving work dir for resume: {self.temp_dir}"
                )
            return
        super().remove_temp()


def find_resume_checkpoint(temp_dir):
    """Return (work_dir, state) for the most recently updated tmp_* dir inside
    temp_dir that holds a readable resume checkpoint, else (None, None).
    Completed runs delete their checkpoint, so anything found is interrupted."""
    if not os.path.isdir(temp_dir):
        return None, None
    candidates = []
    for entry in os.listdir(temp_dir):
        path = os.path.join(temp_dir, entry)
        state_path = os.path.join(path, RESUME_STATE_NAME)
        if not (
            entry.startswith("tmp_")
            and os.path.isdir(path)
            and os.path.isfile(state_path)
        ):
            continue
        try:
            with open(state_path) as f:
                state = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(state, dict) and state.get("version") == RESUME_STATE_VERSION:
            candidates.append((os.path.getmtime(state_path), path, state))
    if not candidates:
        return None, None
    candidates.sort(key=lambda c: c[0])
    _, path, state = candidates[-1]
    return path, state


def prompt_resume_or_clean(temp_dir):
    """If an interrupted run left a checkpoint in temp_dir, ask whether to
    resume it or clear the temp dir and start fresh (the previous behavior).
    Returns (work_dir, state) to resume, or (None, None) to proceed as before.
    Non-interactive runs never resume -- prior batch semantics are preserved."""
    work_dir, state = find_resume_checkpoint(temp_dir)
    if work_dir is None or state is None:
        return None, None
    fp = state.get("fingerprint", {})
    total = len(fp.get("chunks") or [])
    done = sum(1 for c in state.get("chunks", {}).values() if c.get("phase_a"))
    if not sys.stdin.isatty():
        print(
            f"Found resumable checkpoint in {work_dir} ({done}/{total} chunk(s) encoded), "
            f"but stdin is not a tty: keeping previous non-interactive behavior "
            f"(temp dir is cleared unless --no-clean-temp/--keep-temp)."
        )
        return None, None
    print(
        f"Found an interrupted run in {work_dir}:\n"
        f"  input : {fp.get('input', '?')}\n"
        f"  frames: start={fp.get('start', '?')}, total={fp.get('total_frames', '?')}, "
        f"chunk size={fp.get('chunk', '?')}\n"
        f"  done  : {done}/{total} chunk(s) fully encoded (BL+EL+RPU)"
    )
    answer = (
        input(
            "[R]esume it (recompute the plan from the provided input, revalidate, and "
            "continue), or [c]lear temp and start fresh? [R/c] "
        )
        .strip()
        .lower()
    )
    if answer in ("c", "clear", "n", "no"):
        print(
            "Starting fresh; previous run's work dir will be cleared with the temp dir."
        )
        return None, None
    return work_dir, state


def prompt_profile(cli):
    """Ask the user to choose an encoding profile at startup.

    Only prompts when --profile was NOT explicitly passed on the CLI, NOT
    supplied by the saved config, and stdin is a tty (interactive).
    Non-interactive / batch runs, explicit --profile, and config-loaded
    profiles skip the prompt and keep the current cli.profile value.
    """
    if "profile" in getattr(cli, "config_applied", []):
        log().info(f"Using encoding profile from saved config: {cli.profile}")
        return
    explicit = explicit_cli_dests(cli.parser)
    if "profile" in explicit:
        log().info(f"Using encoding profile from CLI: {cli.profile}")
        return
    if not sys.stdin.isatty():
        log().info(
            f"Non-interactive run: using encoding profile '{cli.profile}' "
            "(pass --profile animation|live to override)."
        )
        return
    answer = (
        input("Choose encoding profile: [A]nimation / [L]ive? [A/l] ").strip().lower()
    )
    if answer in ("l", "live"):
        cli.profile = "live"
    else:
        cli.profile = "animation"
    log().info(f"Selected encoding profile: {cli.profile}")


def _file_hash(path):
    """Streaming SHA-256 of a (small) sidecar file; used by resume_fingerprint
    to detect sidecar metadata content changes that a path+size pair misses."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def resume_fingerprint(cli, info, total_frames, chunks):
    """Everything that must be identical for a previous run's encoded chunks to
    be byte-compatible with this run's plan. Recomputed from the provided input
    every start and compared against the checkpoint before anything is reused."""
    return {
        "input": os.path.abspath(cli.input),
        "input_size": os.path.getsize(cli.input),
        "input_metadata": os.path.abspath(cli.input_metadata)
        if cli.input_metadata
        else None,
        "input_metadata_hash": _file_hash(cli.input_metadata)
        if cli.input_metadata
        else None,
        "metadata_offset": cli.metadata_offset,
        "use_case": cli.use_case,
        "profile": cli.profile,
        "start": cli.start,
        "total_frames": total_frames,
        "chunk": cli.chunk,
        "gop_size": info["gop_size"],
        "chunks": [list(c) for c in chunks],
        # Encoder-affecting options the old fingerprint missed: --nr changes BL
        # pixels; input_format selects the DEE decoder; the tool paths select
        # the actual encoder binaries. x265/ffmpeg are stored verbatim (they
        # may resolve via PATH -- abspath would make the fingerprint depend on
        # the CWD); vs_lib/raws_plugin are contractually full paths.
        "nr": bool(cli.nr),
        "input_format": cli.input_format,
        "x265": cli.x265,
        "ffmpeg": cli.ffmpeg,
        "vs_lib": os.path.abspath(cli.vs_lib),
        "raws_plugin": os.path.abspath(cli.raws_plugin),
        # Explicit (pre-derivation) SEI/rate overrides; None when derived from
        # the mezz, which re-derives identically on resume.
        "master_display": cli.master_display or None,
        "max_cll": cli.max_cll or None,
        "vbv": [
            cli.vbv_maxrate,
            cli.vbv_bufsize,
            cli.el_vbv_maxrate,
            cli.el_vbv_bufsize,
        ],
    }


def resume_or_new_state(cli, info, total_frames, chunks):
    """Validate a loaded checkpoint against this run's recomputed plan and return
    it if it matches; otherwise (or on a fresh run) return a new empty state."""
    fingerprint = resume_fingerprint(cli, info, total_frames, chunks)
    saved = getattr(cli, "resume_state", None)
    if saved:
        old = saved.get("fingerprint", {})
        if old == fingerprint:
            done = sum(1 for c in saved.get("chunks", {}).values() if c.get("phase_a"))
            log().info(
                f"Resume checkpoint matches the recomputed plan: {done}/{len(chunks)} "
                f"encoded chunk(s) will be reused."
            )
            return saved
        diffs = sorted(
            k for k in set(old) | set(fingerprint) if old.get(k) != fingerprint.get(k)
        )
        log().warning(
            f"Resume checkpoint does not match this run (changed: {', '.join(diffs)}); "
            f"nothing is reusable -- re-encoding everything inside the reused work dir."
        )
    return {
        "version": RESUME_STATE_VERSION,
        "fingerprint": fingerprint,
        "chunks": {},
        "xml_cll": {},
        "measured_cll": {},
        "master_display": None,
        "max_cll": None,
        "muxed_all": False,
    }


def save_resume_state(state):
    """Atomically persist the checkpoint into the work dir (write + os.replace,
    so a crash mid-write never corrupts an existing checkpoint)."""
    path = fc().get_temp_file(RESUME_STATE_NAME)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w") as f:
            json.dump(state, f, indent=2)
        os.replace(tmp, path)
    except OSError as e:
        log().warning(f"Could not write resume checkpoint {path}: {e}")


class PauseRequested(Exception):
    """Raised at a safe stage boundary after the user pressed Shift+P. Unwinds
    run_chunked back to main(), which exits cleanly with the work dir preserved
    for a later [R]esume -- distinct from RuntimeError so it isn't reported as
    a failure."""


_PAUSE_EVENT = threading.Event()


def stop_now():
    """Shift+C: stop fully and close, immediately. The checkpoint on disk is
    already current as of the last completed chunk (saved at every chunk
    boundary), so the run stays resumable -- only the in-flight chunk's work
    is lost and simply re-encodes on resume (its partial artifacts are ignored:
    plan_reuse only trusts chunks flagged in the checkpoint).

    Windows children are NOT killed when their parent dies, so a plain exit
    would orphan the running x265/dee encoder. taskkill /T /F takes down this
    process's whole tree (children first, then us); the work dir survives
    because nothing that deletes it ever runs."""
    sys.stdout.flush()
    with contextlib.suppress(OSError):
        subprocess.run(
            ["taskkill", "/pid", str(os.getpid()), "/t", "/f"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    os._exit(1)  # taskkill unavailable/refused: die hard anyway (children leak)


def start_pause_watcher():
    """Arm the console hotkeys on a daemon thread. Windows console + tty only
    (msvcrt reads the console input buffer directly, so no Enter needed and the
    running child encoders are unaffected).

      Shift+P  pause: only sets a flag -- nothing is killed mid-encode;
               run_chunked honors it at the next chunk boundary via
               check_pause(), saving the checkpoint and exiting cleanly.
      Shift+C  stop & close: immediate. Kills the in-flight encoder and exits
               now; resumable from the last completed chunk (see stop_now)."""
    if not (_HAS_MSVCRT and sys.stdin.isatty()):
        return

    # Bind msvcrt as a closure default: (a) guarantees watch() references the real
    # module, never the None fallback, since this line only runs when _HAS_MSVCRT;
    # (b) lets the type checker treat it as a concrete module inside the nested fn
    # (it can't narrow a module global from an enclosing scope).
    def watch(_msvcrt=msvcrt):
        if _msvcrt is None:
            raise ImportError("msvcrt unavailable on this platform; hotkeys disabled")
        while True:
            ch = _msvcrt.getwch()
            if ch in ("\x00", "\xe0"):  # arrow/function key prefix: swallow pair
                _msvcrt.getwch()
                continue
            # Uppercase only == Shift held; bare keys are too easy to bump.
            if ch == "P" and not _PAUSE_EVENT.is_set():
                _PAUSE_EVENT.set()
                print(
                    "\nPause requested (Shift+P): finishing the current stage, then "
                    "pausing at the next chunk boundary and saving a resume checkpoint... "
                    "(Shift+C still stops immediately.)"
                )
            elif ch == "C":
                print(
                    "\nStop requested (Shift+C): killing the in-flight encoder and "
                    "closing. Progress up to the last completed chunk is checkpointed; "
                    "run again and choose [R]esume to continue from there."
                )
                stop_now()

    threading.Thread(target=watch, daemon=True, name="pause-watcher").start()
    log().info(
        "Hotkeys armed: Shift+P = pause at the next chunk boundary (checkpointed, "
        "nothing killed); Shift+C = stop fully now (in-flight chunk is lost, "
        "completed chunks stay resumable)."
    )


def check_pause(state):
    """Safe-point gate: if a pause was requested, persist the checkpoint and
    unwind. Called only at boundaries where every completed chunk's state has
    already been flagged, so nothing in-flight is lost."""
    if _PAUSE_EVENT.is_set():
        save_resume_state(state)
        raise PauseRequested


def chunk_files_on_disk(*artifact_names):
    """True when every named artifact still exists in the work dir (disk is the
    source of truth; checkpoint flags alone are never trusted)."""
    return all(os.path.isfile(fc().get_temp_file(n)) for n in artifact_names)


def plan_reuse(state, chunks):
    """Decide up-front, from checkpoint flags cross-checked against what actually
    survived on disk, which chunks skip Phase A (encode) and Phase B (vesmux)
    and whether the concatenated EL stream is reusable.

    Phase B is per-chunk vesmux of EL+RPU only, so a chunk's muxed stream depends
    solely on its own encoded EL+RPU -- surviving chunks stay reusable even when
    a sibling must re-encode. Only the concatenations and the single final
    md_postproc pass (which inject the title-wide MaxCLL) re-run every time.
    Returns (skip_a, skip_b, mux_all_ok) -- two per-chunk bool lists and a flag."""
    n = len(chunks)

    def flagged(i, phase):
        return (
            bool(state["chunks"].get(str(i), {}).get(phase))
            and str(i) in state["xml_cll"]
        )

    mux_all_ok = (
        state.get("muxed_all")
        and all(flagged(i, "phase_b") for i in range(n))
        and chunk_files_on_disk("muxed_all.hevc")
    )
    a_ok, b_ok = [], []
    for i in range(n):
        tag = f"_c{i}"
        a_ok.append(
            flagged(i, "phase_a")
            and chunk_files_on_disk(
                f"bl_encoded{tag}.hevc", f"el_encoded{tag}.hevc", f"rpu{tag}.bin"
            )
        )
        # Post-concat the per-chunk muxed streams are deleted; muxed_all stands in.
        b_ok.append(
            flagged(i, "phase_b")
            and (chunk_files_on_disk(f"muxed{tag}.hevc") or mux_all_ok)
        )

    skip_a = a_ok[:]
    return skip_a, b_ok, mux_all_ok


def use_case_to_target(use_case):
    if "no_mapping" in use_case:
        return "hdr10"
    elif "map_to_1000" in use_case:
        return "hdr10_1000"
    elif "map_to_600" in use_case:
        return "hdr10_600"


def use_case_to_el_type(use_case):
    return "full" if "fel" in use_case else "minimal"


def use_case_to_target_nits(use_case):
    """Return the target mastering-display peak luminance (nits) for --use-case.

    - map_to_600_nits_with_fel                    -> 600 nits
    - map_to_1000_nits_with_fel / _with_mel        -> 1000 nits
    - no_mapping_with_fel / _with_mel              -> 1000 nits (safe default)
    """
    if "map_to_600" in use_case:
        return 600
    elif "map_to_1000" in use_case:
        return 1000
    else:  # no_mapping_*
        return 1000


def build_x265_cmd(
    x265_path,
    vs_lib_path,
    gop_size,
    master_display,
    max_cll,
    vbv_maxrate,
    vbv_bufsize,
    input_vpy_path,
    output_path,
    layer_flags=None,
    concat_flag=False,
    profile="animation",
):
    cmd_list = [x265_path]
    cmd_list += ["--reader-options", f"library={vs_lib_path}"]
    cmd_list += list(COMMON_X265_FLAGS)
    cmd_list += list(PROFILE_X265_FLAGS.get(profile, PROFILE_X265_FLAGS["animation"]))
    if layer_flags:
        cmd_list += list(layer_flags)
    cmd_list += [
        "--rc-lookahead",
        str(gop_size),
        "--keyint",
        str(gop_size),
        "--min-keyint",
        str(gop_size),
    ]
    cmd_list += ["--vbv-bufsize", str(vbv_bufsize), "--vbv-maxrate", str(vbv_maxrate)]
    # Omit --master-display/--max-cll when unset: x265 then pulls both from the clip
    # the .vpy force-tagged (BT.2020/D65, same values dv_cm wrote) and the measured
    # MaxCLL/MaxFALL fallback instead of dying on a literal 'None'.
    if master_display:
        cmd_list += ["--master-display", master_display]
    if max_cll:
        cmd_list += ["--max-cll", max_cll]
    # --hrd-concat sets concatenation_flag=1 in the buffering period SEI at
    # POC 0 (IDR), signaling to decoders this is NOT the first access unit of
    # a concatenation. Required for non-first chunks so BL/EL timestamps
    # align at chunk boundaries
    # Omitted for the first chunk (concatenation_flag=0 = this IS the first AU).
    if concat_flag:
        cmd_list += ["--hrd-concat"]
    cmd_list += ["--output", output_path, "--input", input_vpy_path]
    return cmd_list


def frame_rate_to_fraction(frame_rate):
    """Maps a decimal frame rate back to an exact num/den pair for the vpy
    script (avoids feeding VapourSynth a rounded 23.976/29.97/59.94 float)."""
    ntsc_map = {
        23.976: (24000, 1001),
        29.97: (30000, 1001),
        59.94: (60000, 1001),
    }
    for rate, frac in ntsc_map.items():
        if math.isclose(rate, frame_rate, rel_tol=1e-3):
            return frac
    if math.isclose(frame_rate, round(frame_rate)):
        return (int(round(frame_rate)), 1)
    # fallback for anything unusual: best-effort 1000-denominator fraction
    return (int(round(frame_rate * 1000)), 1000)


def write_vpy_source(vpy_path, raw_yuv_path, width, height, frame_rate, raws_plugin):
    """Writes a VapourSynth wrapper script around the raw yuv420p10le
    intermediate. Runs clip.resize.Point(format=vs.YUV420P10,
    dither_type="none", ...) purely to force-tag top_left chroma siting and
    BT.2020nc/ST.2084/limited-range colorimetry onto the clip before x265
    reads it through its built-in --reader-options vpy plugin.

    Explicitly LoadPlugin()s the vsrawsource DLL (raws_plugin) first:
    StaxRip ships vsrawsource.dll under Apps/Plugins/VS/vsRawSource/, NOT in
    any VapourSynth autoload folder, so without this call core.raws.Source()
    fails with "No attribute with the name raws exists".

    src_fmt is "YUV420P10" -- the 10-bit token matching the yuv420p10le raw
    that dee_dv_cm writes. vsrawsource carries the bit depth inside src_fmt
    and has no separate bitdepth= option (passing one raises "Function does
    not take argument(s) named bitdepth"). Verified byte-exact against a
    yuv420p10le round-trip through VSPipe.
    """
    fps_num, fps_den = frame_rate_to_fraction(frame_rate)
    script = f'''import vapoursynth as vs
core = vs.core

core.std.LoadPlugin(r"{raws_plugin}")

clip = core.raws.Source(
    source=r"{raw_yuv_path}",
    width={width},
    height={height},
    fpsnum={fps_num},
    fpsden={fps_den},
    src_fmt="YUV420P10",
)

clip = clip.resize.Point(
    format=vs.YUV420P10,
    dither_type="none",
    chromaloc_in_s="top_left",
    chromaloc_s="top_left",
    matrix_in_s="2020ncl",
    matrix_s="2020ncl",
    transfer_in_s="st2084",
    transfer_s="st2084",
    primaries_in_s="2020",
    primaries_s="2020",
    range_in_s="limited",
    range_s="limited"
)

clip.set_output()
'''
    with open(vpy_path, "w") as f:
        f.write(script)
    return vpy_path


def configure_bl_decoder(ffmpeg, input_path, output_path):
    # -fps_mode passthrough (not the old -vsync 0): -vsync was removed in the
    # 2026 ffmpeg builds (libavcodec 63). 'passthrough' is its exact 1:1
    # replacement -- emit every decoded frame, never drop/duplicate -- so the raw
    # yuv stays frame-aligned with the BL for dv7_preproc's EL/RPU derivation.
    # Unlike the old global -vsync, -fps_mode is a per-output-stream option and
    # MUST sit after -i (before the output), or ffmpeg rejects it with EINVAL.
    # -nostdin is a global option and goes FIRST, before the first -i.
    return [
        ffmpeg,
        "-nostdin",
        "-y",
        "-f",
        "hevc",
        "-i",
        input_path,
        "-an",
        "-fps_mode",
        "passthrough",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "yuv420p10le",
        output_path,
    ]


def sanity_check(cli):
    sanity_check_apps = {
        "DV_CM": "dee_dv_cm",
        "DV7_PREPROC": "dee_dv7_preproc",
        "POSTPROC": "dee_dv_postproc",
        "VESMUX": "dee_dv_vesmux",
        "MEDIAINFO": "mediainfo",
    }
    for tag, app in sanity_check_apps.items():
        if call_sanity_check(
            tag,
            [os.path.join(cli.toolset_dir, app), "-h"],
            "print_only",
            None,
            log().errors,
        ):
            raise RuntimeError

    if call_sanity_check(
        "FFMPEG", [cli.ffmpeg, "-version"], "print_only", None, log().errors
    ):
        raise RuntimeError

    if call_sanity_check(
        "X265", [cli.x265, "--version"], "print_only", None, log().errors
    ):
        raise RuntimeError

    license_check_apps = [
        "dee_dv_cm",
        "dee_dv7_preproc",
        "dee_dv_postproc",
        "dee_dv_vesmux",
    ]
    for app in license_check_apps:
        if call(
            "LICENSE_CHECK",
            [os.path.join(cli.toolset_dir, app), "-l", cli.license],
            "all",
            log().errors,
        ):
            raise RuntimeError

    check_extention(cli.output, (".h265", ".265", ".hevc"))
    if cli.output_bl:
        check_extention(cli.output_bl, (".h265", ".265", ".hevc"))


def stage_bl_raw(cli, info, tag="", start=None, duration=None):
    """dee_dv_cm: mezz -> raw BL yuv420p10le (3840x2160) + HDR metadata txt.

    tag suffixes the temp names so per-chunk outputs don't clobber each other
    (register_temp_file() deletes any pre-existing file at the same path).
    start/duration override cli.start/cli.duration for a single chunk's
    absolute frame window; None (the default) preserves single-shot behavior.
    """
    start = cli.start if start is None else start
    duration = cli.duration if duration is None else duration
    bl_raw_out = fc().register_temp_file(f"bl_raw{tag}.yuv")
    bl_md_out = f"bl_hdr_md{tag}.txt"

    dv_cm_cfg = {
        "license": cli.license,
        "overwrite": 1,
        "progress": "0",
        "input-format": cli.input_format,
        "resize-options": f"scale={BL_RESOLUTION}"
        if info["input_resolution"] != BL_RESOLUTION
        else None,
        "input": cli.input,
        "input-metadata": cli.input_metadata,
        "target": use_case_to_target(cli.use_case),
        "metadata-offset": cli.metadata_offset,
        "start": start,
        "duration": duration,
        "decoder": dv.get_decoder(cli.input_format),
        "output": bl_raw_out,
        "output-metadata": fc().register_temp_file(bl_md_out),
        "temp-dir": fc().get_temp_dir(),
        "keep-temp": cli.keep_temp,
    }
    dv_cm = cmd.DvPreproc(
        os.path.join(cli.toolset_dir, "dee_dv_cm"), dv_cm_cfg
    ).get_cmd()
    if call(
        "DV_CM",
        dv_cm,
        cli.print_all,
        log().errors,
        log().infos,
        None,
        decorate,
        "DV_CM",
    ):
        raise RuntimeError

    return bl_raw_out, bl_md_out


def stage_encode_bl(cli, info, bl_raw_path, tag="", cll_seed=None, concat_flag=False):
    """external x265 (patman): raw BL yuv -> BL.hevc, fed through a generated
    VapourSynth wrapper that force-tags chroma siting/colorimetry.

    cll_seed overrides cli.max_cll for the encode -- chunked runs pass the
    running measured max so chunk IDRs don't signal the source XML's 0,0.
    Defaults to cli.max_cll, preserving single-shot behavior.

    concat_flag: when True, pass --hrd-concat to x265 so the buffering
    period SEI at POC 0 sets concatenation_flag=1 (this AU is NOT the first
    in a concatenation). Required for non-first chunks; omitted for chunk 0."""
    max_cll = cll_seed if cll_seed else cli.max_cll
    bl_hevc_out = fc().register_temp_file(f"bl_encoded{tag}.hevc")
    width, height = BL_RESOLUTION.split("x")
    bl_vpy = fc().register_temp_file(f"bl_source{tag}.vpy")
    write_vpy_source(
        bl_vpy, bl_raw_path, width, height, info["frame_rate"], cli.raws_plugin
    )
    bl_flags = list(FIXED_X265_BL_FLAGS)
    if cli.nr:
        bl_flags += ["--nr-inter", "400", "--nr-intra", "100"]
    x265_cmd = build_x265_cmd(
        cli.x265,
        cli.vs_lib,
        info["gop_size"],
        cli.master_display,
        max_cll,
        cli.vbv_maxrate,
        cli.vbv_bufsize,
        bl_vpy,
        bl_hevc_out,
        layer_flags=bl_flags,
        concat_flag=concat_flag,
        profile=cli.profile,
    )
    if call(
        "BL_ENCODER_X265",
        x265_cmd,
        cli.print_all,
        log().errors,
        log().infos,
        None,
        decorate,
        "BL_ENCODER_X265",
    ):
        raise RuntimeError
    return bl_hevc_out


def stage_decode_bl(cli, bl_hevc_path, tag=""):
    """ffmpeg: decode the raw x265 BL back to raw yuv420p10le, for EL reference
    (the reference workflow also decodes the un-postproc'd BL encode).

    NOTE on paths: fc().register_temp_file() already returns a FULL path
    (common/filectrl.py joins temp_dir), and get_temp_file() over a full path
    is a no-op on Windows (os.path.join yields the absolute operand). The
    double-wrap below is kept for symmetry with bare-name call sites; it is
    harmless."""
    bl_decoded_out = fc().register_temp_file(f"bl_decoded{tag}.yuv")
    decoder = configure_bl_decoder(
        cli.ffmpeg, fc().get_temp_file(bl_hevc_path), fc().get_temp_file(bl_decoded_out)
    )
    if call(
        "BL_DECODER",
        decoder,
        cli.print_all,
        log().errors,
        log().infos,
        None,
        decorate,
        "BL_DECODER",
    ):
        raise RuntimeError
    return bl_decoded_out


# -----------------------------------------------------------------------
# BT.2020 (non-constant luminance) YCbCr→R'G'B' coefficients.
# Derived from KR=0.2627, KB=0.0593, KG=0.6780 (ITU-R BT.2020-2).
#   R' = Y' + 1.4746·Cr     (1.4746 = 2·(1−KR))
#   G' = Y' − 0.1646·Cb − 0.5714·Cr
#   B' = Y' + 1.8814·Cb     (1.8814 = 2·(1−KB))
# Used for CTA-861.3 spec-correct MaxCLL/MaxFALL: per-pixel light level
# is max(R',G',B') after EOTF, NOT the encoded luma sample Y'.
# -----------------------------------------------------------------------
_BT2020_CR_R = 1.4746
_BT2020_CB_G = -0.1646
_BT2020_CR_G = -0.5714
_BT2020_CB_B = 1.8814


def pq_signal_to_nits_np(signal):
    """Vectorized ST.2084 EOTF for numpy arrays.

    Maps a normalized PQ signal in [0, 1] to absolute luminance (cd/m²).

    Since PQ EOTF is monotonic, max(EOTF(R'), EOTF(G'), EOTF(B')) =
    EOTF(max(R', G', B')) — so we can take the per-pixel max in code
    space and apply EOTF once, avoiding 3× the EOTF evaluations."""
    signal = np.clip(signal, 0.0, 1.0)
    powed = np.power(signal, 1.0 / _PQ_M2)
    num = np.maximum(powed - _PQ_C1, 0.0)
    den = _PQ_C2 - _PQ_C3 * powed
    result = np.zeros_like(signal, dtype=np.float64)
    valid = den > 0
    result[valid] = 10000.0 * np.power(num[valid] / den[valid], 1.0 / _PQ_M1)
    return result


def measure_cll_from_raw(
    cli, raw_yuv_path, width, height, frame_rate, max_nits=None, max_workers=1
):
    """Scan a raw yuv420p10le BL for real MaxCLL/MaxFALL, returning
    (maxcll, maxfall) in integer nits.

    max_nits: optional cap (see use_case_to_target_nits). MaxCLL/MaxFALL are
    clamped to this value so the measured content-light-level can never
    exceed the mastering-display peak baked into the SEI/RPU L6 -- e.g.
    MaxCLL=4000 alongside a 1000-nit --master-display is inconsistent HDR10
    metadata. None (the default) leaves the measurement uncapped.

    max_workers: number of threads to use for parallel segment processing.
    When > 1, the file is split into contiguous segments processed concurrently
    by a ThreadPoolExecutor. Results are combined (max of per-segment maxima
    for BOTH MaxCLL and MaxFALL — MaxFALL is a max over frames, so segment
    maxima merge with a plain max). Default 1 (sequential).

    Reads the raw YUV planes directly with numpy and computes the true
    per-pixel max(R,G,B) light level per CTA-861.3:

      1. Read Y, U, V planes as 10-bit uint16 samples (little-endian)
      2. Upsample chroma 4:2:0 → 4:4:4 (nearest-neighbor, matching
         top-left siting set by the VapourSynth wrapper)
      3. Convert YCbCr → R'G'B' (BT.2020 non-constant-luminance,
         limited range, normalized to [0, 1])
      4. Clamp R'G'B' to [0, 1]
      5. Per pixel: max_signal = max(R', G', B')
         (PQ EOTF is monotonic, so max in code space = max in nits)
      6. Apply ST.2084 EOTF per pixel → nits
      7. MaxCLL = max over all pixels and frames of per-pixel nits
      8. MaxFALL = max over all frames of frame-average per-pixel nits

    This replaces the previous ffmpeg signalstats-based measurement.
    signalstats documents YMAX/YAVG as "expressed in range of [0-255]"
    across all ffmpeg versions (4.1–8.0+), meaning 10-bit codes were
    quantized to 8-bit before the EOTF — a severe underestimate, not a
    conservative approximation. The previous luma-only approach was also
    conservative (Y' ≤ max(R',G',B') always), understating MaxCLL/
    MaxFALL on saturated highlights (neon, gelled lights, colored
    practicals). This implementation is spec-exact per CTA-861.3.

    The `cli` and `frame_rate` parameters are retained for API
    compatibility with stage_measure_cll but are no longer used (no
    ffmpeg subprocess is needed — we read pixels directly).

    Requires numpy.
    """
    if not os.path.isfile(raw_yuv_path):
        log().warning(f"BL decoded raw file not found: {raw_yuv_path}")
        return None
    if os.path.getsize(raw_yuv_path) == 0:
        log().warning(f"BL decoded raw file is empty: {raw_yuv_path}")
        return None

    y_samples = width * height
    uv_w, uv_h = width // 2, height // 2
    uv_samples = uv_w * uv_h
    y_plane_bytes = y_samples * 2  # 10-bit packed in 16-bit LE words
    uv_plane_bytes = uv_samples * 2
    frame_bytes = y_plane_bytes + 2 * uv_plane_bytes

    # 10-bit limited-range anchors (BT.2020 / CTA-861)
    y_black, y_white = 64.0, 940.0  # Y:  [64, 940], excursion 876
    uv_offset, uv_range = 512.0, 896.0  # CbCr: [64, 960], center 512, excursion 896

    # --- Compute total frames from file size ---
    file_size = os.path.getsize(raw_yuv_path)
    total_frames = file_size // frame_bytes

    # --- Per-segment measurement helper ---
    def _measure_segment(start_frame, num_frames):
        """Measure MaxCLL/MaxFALL for a contiguous segment of frames."""
        seg_max_nits = 0.0
        seg_max_frame_avg = 0.0
        seg_count = 0
        try:
            with open(raw_yuv_path, "rb") as f:
                f.seek(start_frame * frame_bytes)
                for _ in range(num_frames):
                    frame_data = f.read(frame_bytes)
                    if len(frame_data) < frame_bytes:
                        break

                    # --- Parse planes as LE uint16, mask to 10 bits ---
                    y_u16 = np.frombuffer(
                        frame_data[:y_plane_bytes], dtype="<u2", count=y_samples
                    )
                    cb_u16 = np.frombuffer(
                        frame_data[y_plane_bytes : y_plane_bytes + uv_plane_bytes],
                        dtype="<u2",
                        count=uv_samples,
                    )
                    cr_u16 = np.frombuffer(
                        frame_data[y_plane_bytes + uv_plane_bytes :],
                        dtype="<u2",
                        count=uv_samples,
                    )

                    y_raw = (y_u16 & 0x3FF).astype(np.float64)
                    cb_raw = (cb_u16 & 0x3FF).astype(np.float64)
                    cr_raw = (cr_u16 & 0x3FF).astype(np.float64)

                    # --- Normalize to [0, 1] (BT.2020 limited range) ---
                    yn = (y_raw - y_black) / (y_white - y_black)
                    cbn = (cb_raw - uv_offset) / uv_range
                    crn = (cr_raw - uv_offset) / uv_range

                    # --- Reshape to 2D ---
                    yn = yn.reshape(height, width)
                    cbn = cbn.reshape(uv_h, uv_w)
                    crn = crn.reshape(uv_h, uv_w)

                    # --- Upsample chroma 4:2:0 → 4:4:4 (nearest-neighbor) ---
                    cbn_up = np.repeat(np.repeat(cbn, 2, axis=0), 2, axis=1)
                    crn_up = np.repeat(np.repeat(crn, 2, axis=0), 2, axis=1)

                    # --- BT.2020 YCbCr → R'G'B' (non-constant-luminance) ---
                    max_rgb = yn + _BT2020_CR_R * crn_up  # R'
                    max_rgb = np.maximum(
                        max_rgb, yn + _BT2020_CB_G * cbn_up + _BT2020_CR_G * crn_up
                    )
                    max_rgb = np.maximum(max_rgb, yn + _BT2020_CB_B * cbn_up)

                    # Clamp to valid PQ signal range [0, 1]
                    np.clip(max_rgb, 0.0, 1.0, out=max_rgb)

                    # --- Apply EOTF per pixel → nits ---
                    pixel_nits = pq_signal_to_nits_np(max_rgb)

                    # --- MaxCLL: brightest single pixel in this frame ---
                    frame_max = float(pixel_nits.max())
                    if frame_max > seg_max_nits:
                        seg_max_nits = frame_max

                    # --- MaxFALL: frame-average light level ---
                    frame_avg = float(pixel_nits.mean())
                    if frame_avg > seg_max_frame_avg:
                        seg_max_frame_avg = frame_avg

                    seg_count += 1
        except OSError as e:
            log().warning(f"Error reading BL decoded raw {raw_yuv_path}: {e}")
            return None

        if seg_count == 0:
            return None
        return seg_max_nits, seg_max_frame_avg, seg_count

    # --- Parallel or sequential measurement ---
    if max_workers > 1 and total_frames >= max_workers * 2:
        # Split into contiguous segments for parallel processing
        frames_per_segment = total_frames // max_workers
        segments = []
        for i in range(max_workers):
            start = i * frames_per_segment
            end = total_frames if i == max_workers - 1 else (i + 1) * frames_per_segment
            segments.append((start, end - start))

        with ThreadPoolExecutor(max_workers=max_workers) as ex:
            futures = [ex.submit(_measure_segment, s, c) for s, c in segments]
            results = [f.result() for f in futures]

        # Filter out failed segments
        ok_results = [r for r in results if r is not None]
        if len(ok_results) < len(results):
            log().warning(
                f"{len(results) - len(ok_results)} CLL segment(s) failed; "
                "measurement may be understated."
            )
        if not ok_results:
            log().warning(
                "All MaxCLL measurement segments failed; leaving L6 unchanged (0,0)."
            )
            return None

        # Combine: max of maxes for BOTH — MaxFALL is the MAX over FRAMES of
        # per-frame average light level (CTA-861.3), so each segment's running
        # max combines with a plain max; averaging here would dilute bright
        # peaks toward the content mean.
        global_max_nits = max(r[0] for r in ok_results)
        max_frame_avg_nits = max(r[1] for r in ok_results)
        frame_count = sum(r[2] for r in ok_results)
    else:
        # Sequential (single-threaded) measurement
        result = _measure_segment(0, total_frames)
        if result is None:
            log().warning(
                "MaxCLL measurement produced no frames; leaving L6 unchanged (0,0)."
            )
            return None
        global_max_nits, max_frame_avg_nits, frame_count = result

    maxcll = int(math.ceil(global_max_nits))
    maxfall = int(math.ceil(max_frame_avg_nits))

    if max_nits is not None:
        maxcll = min(maxcll, max_nits)
        maxfall = min(maxfall, max_nits)

    return maxcll, maxfall


def stage_measure_cll(cli, bl_decoded_path, info, tag="", max_nits=None, max_workers=1):
    """Measure MaxCLL/MaxFALL from a decoded BL yuv (reuses the decode the pipeline
    already does for the EL reference -- no extra full decode). Returns a
    'MaxCLL,MaxFALL' string matching dv.hdr_md_max_cll's format, or None on failure.

    max_nits: forwarded to measure_cll_from_raw as the use-case-derived cap
    (see use_case_to_target_nits).

    max_workers: number of threads for parallel segment processing in
    measure_cll_from_raw (default 1 = sequential)."""
    bl_w, bl_h = (int(x) for x in BL_RESOLUTION.split("x"))
    measured = measure_cll_from_raw(
        cli,
        fc().get_temp_file(bl_decoded_path),
        bl_w,
        bl_h,
        info["frame_rate"],
        max_nits=max_nits,
        max_workers=max_workers,
    )
    if measured is None:
        return None
    maxcll, maxfall = measured
    result = f"{maxcll},{maxfall}"
    log().info(
        f"Measured BL{tag} content light level: MaxCLL={maxcll} MaxFALL={maxfall} nits."
    )
    return result


def stage_el_raw_rpu(cli, info, bl_decoded_path, tag="", start=None, duration=None):
    """dee_dv7_preproc: mezz + REAL decoded BL -> raw EL yuv420p10le (1920x1080) + RPU.

    tag suffixes the temp names for per-chunk isolation. start/duration override
    cli.start/cli.duration for a single chunk's absolute mezz window. The EL/RPU
    frame count is NOT taken from `duration` (which can disagree with what
    dee_dv_cm actually wrote) -- it is measured from the real decoded-BL raw on
    disk via measured_frame_count(), so the EL is locked to the SAME number of
    frames as the BL it will be interleaved with."""
    start = cli.start if start is None else start
    duration = cli.duration if duration is None else duration
    el_raw_out = fc().register_temp_file(f"el_raw{tag}.yuv")
    rpu_out = fc().register_temp_file(f"rpu{tag}.bin")
    bl_width, bl_height = BL_RESOLUTION.split("x")
    bl_w_int, bl_h_int = int(bl_width), int(bl_height)

    # SINGLE SOURCE OF TRUTH: the decoded BL's actual frame count on disk.
    bl_frame_count = measured_frame_count(
        fc().get_temp_file(bl_decoded_path), bl_w_int, bl_h_int
    )
    try:
        duration_int = int(str(duration))
    except (TypeError, ValueError):
        duration_int = -1
    if duration_int > 0 and duration_int != bl_frame_count:
        log().error(
            f"stage_el_raw_rpu: requested duration ({duration_int}) does not match the "
            f"decoded base layer's actual frame count ({bl_frame_count}); EL/BL would be "
            f"misaligned -- aborting.",
            throw=False,
        )
        raise RuntimeError(
            f"stage_el_raw_rpu: duration ({duration_int}) != measured BL frame count "
            f"({bl_frame_count})."
        )

    dv7preproc_cfg = {
        "license": cli.license,
        "overwrite": 1,
        "progress": "0",
        "input-format": cli.input_format,
        "resize-options": f"scale={BL_RESOLUTION}"
        if info["input_resolution"] != BL_RESOLUTION
        else None,
        "input": cli.input,
        "input-metadata": cli.input_metadata,
        "input-bl-format": (
            f"raw:pix_fmt=yuv420p10le:width={bl_width}:height={bl_height}:"
            f"target={use_case_to_target(cli.use_case)}:streaming=1:"
            f"frame_count={bl_frame_count}"
        ),
        "input-bl": fc().get_temp_file(bl_decoded_path),
        "el-type": use_case_to_el_type(cli.use_case),
        "metadata-offset": cli.metadata_offset,
        "max-scene-frames": max_scene_frames(info["gop_size"]),
        "start": start,
        "duration": duration,
        "decoder": dv.get_decoder(cli.input_format),
        "output": el_raw_out,
        "output-rpu": rpu_out,
        "temp-dir": fc().get_temp_dir(),
        "keep-temp": cli.keep_temp,
    }
    dv7preproc = cmd.Dv7Preproc(
        os.path.join(cli.toolset_dir, "dee_dv7_preproc"), dv7preproc_cfg
    ).get_cmd()
    if call(
        "DV7_PREPROC",
        dv7preproc,
        cli.print_all,
        log().errors,
        log().infos,
        None,
        decorate,
        "DV7_PREPROC",
    ):
        raise RuntimeError
    return el_raw_out, rpu_out


def stage_encode_el(cli, info, el_raw_path, tag="", concat_flag=False):
    """external x265: raw EL yuv -> EL.hevc, same tuning as BL, fed
    through a generated VapourSynth wrapper (see stage_encode_bl).
    concat_flag: same as stage_encode_bl -- pass --hrd-concat for non-first
    chunks so EL buffering period SEI concatenation_flag=1 matches BL."""
    el_hevc_out = fc().register_temp_file(f"el_encoded{tag}.hevc")
    width, height = EL_RESOLUTION.split("x")
    el_vpy = fc().register_temp_file(f"el_source{tag}.vpy")
    write_vpy_source(
        el_vpy, el_raw_path, width, height, info["frame_rate"], cli.raws_plugin
    )
    x265_cmd = build_x265_cmd(
        cli.x265,
        cli.vs_lib,
        info["gop_size"],
        None,
        None,
        cli.el_vbv_maxrate,
        cli.el_vbv_bufsize,
        el_vpy,
        el_hevc_out,
        layer_flags=FIXED_X265_EL_FLAGS,
        concat_flag=concat_flag,
        profile=cli.profile,
    )
    if call(
        "EL_ENCODER_X265",
        x265_cmd,
        cli.print_all,
        log().errors,
        log().infos,
        None,
        decorate,
        "EL_ENCODER_X265",
    ):
        raise RuntimeError
    return el_hevc_out


def stage_vesmux(cli, el_hevc_path, rpu_path, tag=""):
    """dee_dv_vesmux: combine EL + RPU into the enhancement-layer VES. Reference
    workflow order (dv_profile_7_workflow.py): the BL is NOT muxed here -- the
    md_postproc pass combines it with the muxed EL afterwards."""
    mux_out = fc().register_temp_file(f"muxed{tag}.hevc")
    vesmux_cfg = {
        "license": cli.license,
        "overwrite": 1,
        "input-el": fc().get_temp_file(el_hevc_path),
        "input-rpu": fc().get_temp_file(rpu_path),
        "output": mux_out,
    }
    vesmux = cmd.DvVesmux(
        os.path.join(cli.toolset_dir, "dee_dv_vesmux"), vesmux_cfg
    ).get_cmd()
    if call(
        "VES_MUXER",
        vesmux,
        cli.print_all,
        log().errors,
        log().infos,
        None,
        decorate,
        "VES_MUXER",
    ):
        raise RuntimeError
    return mux_out


def stage_postproc_final(cli, mux_path, bl_path, max_cll=None):
    """dee_dv_postproc, dv-profile=7: the reference workflow's single
    dv_md_postproc pass -- input is the vesmuxed EL+RPU stream, input-bl is the
    BL encode. It produces the post-processed EL VES and the post-processed BL
    (the BL is always emitted -- the final interleave needs it; the caller
    decides whether to also keep it as the --output-bl deliverable).

    max_cll ('MaxCLL,MaxFALL', measured from BL pixels): passed explicitly so the
    RPU's L6 DM block gets the real content light level, not the source XML's 0,0
    placeholder -- a bare pair updates BOTH the SEI and RPU L6 per the tool's
    morehelp. None leaves the tool's 'auto' default (highest values found in the
    input bitstream), which is what the reference template signals (max_cll=-1)."""
    final_out = fc().register_temp_file("final_output.hevc")
    postproc_cfg = {
        "license": cli.license,
        "overwrite": 1,
        "progress": "0",
        "max-cll": max_cll,
        "input": fc().get_temp_file(mux_path),
        "input-bl": fc().get_temp_file(bl_path),
        "dv-profile": "7",
        "output": final_out,
    }
    bl_out = fc().register_temp_file("bl_final.hevc")
    postproc_cfg["output-bl"] = bl_out
    postproc = cmd.DvPostproc(
        os.path.join(cli.toolset_dir, "dee_dv_postproc"), postproc_cfg
    ).get_cmd()
    if call(
        "FINAL_POSTPROC",
        postproc,
        cli.print_all,
        log().errors,
        log().infos,
        None,
        decorate,
        "FINAL_POSTPROC",
    ):
        raise RuntimeError
    return final_out, bl_out


def split_el_rpu(src_path, el_out_path, rpu_out_path, chunk_size=8 * 1024 * 1024):
    """Split a vesmux'd/postproc'd EL+RPU HEVC stream back into a bare EL stream
    (RPU NAL units, type 62, dropped) and a separate RPU file, because
    dee_dv_vesmux insists on --input-rpu as its own file.

    Streaming implementation: reads src_path in chunk_size-byte chunks and
    maintains a rolling buffer around Annex-B start-code boundaries --
    never loads the whole (potentially multi-GB) stream into memory at once.
    Only the final, still-possibly-incomplete NAL of each read is held back
    into the next iteration's buffer.

    Handles both 4-byte (00 00 00 01) and 3-byte (00 00 01) Annex-B start
    codes; DEE's vesmux emits 4-byte, but x265 VCL NALs may use 3-byte.
    The 3-byte form is normalized to 4-byte on write.

    The RPU file format matches what dee_dv7_preproc --output-rpu produces and
    what vesmux consumes: per RPU, a 4-byte Annex-B start code followed by the
    NAL payload WITHOUT its 2-byte HEVC NAL header (7c 01). Verified
    byte-identical to `dovi_tool extract-rpu` output on a DEE-produced stream.

    Returns the number of RPU NALs found (one per frame expected). Raises
    RuntimeError if zero RPU NALs are found -- muxing an EL stream with an
    empty RPU file would silently produce an invalid Dolby Vision stream."""
    START_CODE_4 = b"\x00\x00\x00\x01"
    START_CODE_3 = b"\x00\x00\x01"

    def find_start_codes(buf):
        """Return sorted list of (offset, length) for 3/4-byte start codes, preferring 4-byte.

        Uses C-level ``find`` for speed (100 MB in ~0.02 s vs 21 s for byte loop).
        A 4-byte code always shadows its trailing 3-byte suffix (the inner
        ``00 00 01`` sits exactly one byte later); a shared start offset for
        both forms is impossible (byte[idx+2] would need to be 01 and 00 at
        once). So the only real choice is positional: whichever complete start
        code begins first wins, and any 3-byte hit at idx4+1 is the shadow of
        the 4-byte winner."""
        positions = []
        pos = 0
        buflen = len(buf)
        while pos < buflen - 2:
            idx4 = buf.find(START_CODE_4, pos)
            if idx4 == -1:
                idx3 = buf.find(START_CODE_3, pos)
                if idx3 == -1:
                    break
                positions.append((idx3, 3))
                pos = idx3 + 3
                continue
            idx3 = buf.find(START_CODE_3, pos)
            if idx3 != -1 and idx3 < idx4:
                # Genuine standalone 3-byte SC beginning before the next 4-byte.
                positions.append((idx3, 3))
                pos = idx3 + 3
            else:
                # idx4 wins; any idx3 found at/after it is just its shadow.
                positions.append((idx4, 4))
                pos = idx4 + 4
        positions.sort()
        return positions

    n_rpu = 0
    buf = bytearray()

    with (
        open(src_path, "rb") as f,
        open(el_out_path, "wb") as el_out,
        open(rpu_out_path, "wb") as rpu_out,
    ):
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            buf.extend(chunk)

            positions = find_start_codes(buf)

            # Need at least two start codes to know any NAL's true end.
            if len(positions) < 2:
                continue
            # Emit every NAL that lies fully between two start codes; hold
            # the last start code back since the NAL it begins may still be
            # receiving bytes from the next chunk.
            last_sc_off, last_sc_len = positions[-1]
            for i in range(len(positions) - 1):
                sc_off, sc_len = positions[i]
                nal_start = sc_off + sc_len
                nal_end = positions[i + 1][0]
                if nal_end - nal_start < 2:
                    continue
                nal_type = (buf[nal_start] >> 1) & 0x3F

                if nal_type == 62:  # Dolby Vision RPU
                    rpu_out.write(START_CODE_4)
                    rpu_out.write(bytes(buf[nal_start + 2 : nal_end]))
                    n_rpu += 1
                else:
                    el_out.write(START_CODE_4)
                    el_out.write(bytes(buf[nal_start:nal_end]))

            buf = buf[last_sc_off:]

        # EOF: whatever remains in buf (if anything) is the final, now-complete NAL.
        positions = find_start_codes(buf)
        if positions:
            sc_off, sc_len = positions[0]
            nal_start = sc_off + sc_len
            if len(buf) - nal_start >= 2:
                nal_type = (buf[nal_start] >> 1) & 0x3F
                if nal_type == 62:
                    rpu_out.write(START_CODE_4)
                    rpu_out.write(bytes(buf[nal_start + 2 :]))
                    n_rpu += 1
                else:
                    el_out.write(START_CODE_4)
                    el_out.write(bytes(buf[nal_start:]))

    if n_rpu == 0:
        raise RuntimeError(
            f"No RPU NALs (type 62) found in {src_path}. "
            "Cannot produce a valid Dolby Vision stream from this EL VES."
        )
    return n_rpu


def stage_vesmux_interleave(cli, bl_path, el_rpu_path):
    """Final deliverable step: interleave the post-processed BL with the
    post-processed EL+RPU into a single dual-layer Profile-7 elementary stream
    (BL 2160p + EL 1080p + RPU) -- the layout MKV/MP4 muxers and studio UHD-BD
    remuxes carry. Without this step the pipeline only produced the Blu-ray
    authoring deliverables (separate BL and EL+RPU files), which mkvmerge
    cannot combine into a dual-layer track.

    dee_dv_vesmux requires the RPU as a separate file, so the RPU is first
    split back out of the EL VES (split_el_rpu) and the bare EL is muxed with
    BL + RPU in one pass. The RPU NALs vesmux re-inserts are byte-identical to
    the ones that were in the EL VES."""
    el_norpu = fc().register_temp_file("el_norpu.hevc")
    rpu_ext = fc().register_temp_file("rpu_extracted.bin")
    n_rpu = split_el_rpu(
        fc().get_temp_file(el_rpu_path),
        fc().get_temp_file(el_norpu),
        fc().get_temp_file(rpu_ext),
    )
    log().info(f"Split post-processed EL VES: {n_rpu} RPU NALs extracted for re-mux.")

    # EXACT-equality invariant: one RPU NAL per EL frame, and the EL frame count
    # must equal the base layer's frame count, otherwise BL and EL arrive
    # desynchronized at playback (JRVR drops every unpaired enhancement frame). The
    # base layer is a single-layer HEVC ES, so probe_frame_count tallies its
    # frames directly. This is a backstop: measured_frame_count already locked the
    # EL to the decoded BL earlier; if this still disagrees, abort rather than
    # author a misaligned dual-layer stream.
    bl_frame_count = probe_frame_count(cli.ffmpeg, fc().get_temp_file(bl_path))
    if bl_frame_count > 0:
        if n_rpu != bl_frame_count:
            raise RuntimeError(
                f"EL/RPU frame count ({n_rpu}) does not match base-layer frame count "
                f"({bl_frame_count}); BL/EL would be misaligned -- aborting the final "
                f"interleave."
            )
    else:
        log().warning(
            f"BL frame probe failed ({bl_frame_count}); skipping the "
            "n_rpu == BL frame-count alignment check."
        )
    mux_out = fc().register_temp_file("interleaved.hevc")
    vesmux_cfg = {
        "license": cli.license,
        "overwrite": 1,
        "input-bl": fc().get_temp_file(bl_path),
        "input-el": fc().get_temp_file(el_norpu),
        "input-rpu": fc().get_temp_file(rpu_ext),
        "output": mux_out,
    }
    vesmux = cmd.DvVesmux(
        os.path.join(cli.toolset_dir, "dee_dv_vesmux"), vesmux_cfg
    ).get_cmd()
    if call(
        "FINAL_VESMUX",
        vesmux,
        cli.print_all,
        log().errors,
        log().infos,
        None,
        decorate,
        "FINAL_VESMUX",
    ):
        raise RuntimeError
    cleanup_intermediates(cli, el_norpu, rpu_ext)  # folded into the interleaved stream
    return mux_out


def cleanup_intermediates(cli, *temp_names):
    """Delete consumed temp intermediates mid-run so peak scratch usage stays
    bounded -- at full source length bl_raw.yuv and bl_decoded.yuv are each
    ~2.7 TB of raw 4K 10-bit, and freeing each as soon as its last consumer
    finishes roughly halves the disk high-water mark.

    No-op when --keep-temp 1 (mirrors FileCtrl.remove_temp's keep_temp gate).
    Safe to delete registered temp files here because run() never calls
    FileCtrl.check_registered_files(), so nothing re-validates their presence.
    """
    if cli.keep_temp:
        return
    for name in temp_names:
        path = fc().get_temp_file(name)
        try:
            if os.path.isfile(path):
                freed_gib = os.path.getsize(path) / (1024**3)
                os.remove(path)
                log().info(
                    f"Freed intermediate {os.path.basename(path)} ({freed_gib:.2f} GiB)."
                )
        except OSError as e:
            log().info(f"Could not remove intermediate {path}: {e}")


def compute_chunks(start, total_frames, gop_size, chunk_size):
    """Split [start, start+total_frames) into (chunk_start, chunk_len) windows of
    chunk_size frames, mirroring the Dolby chunked reference's get_chunks(): the
    final chunk absorbs the remainder, and if that tail would be shorter than
    2*gop_size it is merged into the previous chunk. Each chunk must span >= 2
    closed GOPs for IDR-led byte-concatenation to stay conformant."""
    end = start + total_frames  # exclusive
    chunks = [[s, min(chunk_size, end - s)] for s in range(start, end, chunk_size)]
    if len(chunks) > 1 and chunks[-1][1] < 2 * gop_size:
        chunks[-2][1] += chunks[-1][1]
        chunks.pop()
    return [(s, length) for s, length in chunks]


def auto_chunk_size(target_frames, gop_size, total_frames):
    """Pick an automatic chunk size: the largest whole number of GOPs that is
    <= target_frames, floored at 2*GOP (the minimum for conformant IDR-led
    concatenation). Returns 0 (single-shot) when the whole clip is shorter than
    2*GOP, since it can't be split into two conformant chunks."""
    if total_frames < 2 * gop_size:
        return 0
    gops_per_chunk = max(target_frames // gop_size, 2)
    return gops_per_chunk * gop_size


def measured_frame_count(raw_yuv_path, width, height):
    """Return the frame count of a raw yuv420p10le file from its size on disk.

    This is the SINGLE source of truth for how many frames a layer actually
    contains: file_size / (width * height * 3) bytes-per-frame. MediaInfo's
    FrameCount and dee_dv_cm's timecode-derived count can each disagree with the
    real decoded frame count by a frame (23.976040... vs 24000/1001 rounding),
    which is exactly what desynchronizes BL and EL and makes JRVR drop every
    unpaired enhancement-layer frame. Everything downstream that needs a frame
    count MUST use this measured value, never an independently computed one."""
    frame_bytes = width * height * 3  # yuv420p10le: 2 bytes/sample, 1.5 samples/px
    if not os.path.isfile(raw_yuv_path):
        raise RuntimeError(
            f"Cannot measure frame count: raw file missing: {raw_yuv_path}"
        )
    size = os.path.getsize(raw_yuv_path)
    return size // frame_bytes


def get_total_frames(cli, info):
    """Frame count to process starting at cli.start: the user's --duration/--end
    if set (>0; reconfigure already converted --end to a count-from-start), else
    the source's remaining frames = MediaInfo FrameCount - cli.start. dee_dv_cm's
    --duration -1 gives no count back, so the chunk planner reads FrameCount from
    MediaInfo to know where the clip ends. Subtracting start keeps the last chunk
    from running past EOF when --start is used without --duration.

    NOTE: the MediaInfo subtraction is only used for CHUNK PLANNING. The value
    that actually drives BL/EL frame alignment is `measured_frame_count()` (see
    stage_el_raw_rpu), which derives the EL's frame count from the decoded BL's
    real size on disk -- never from this MediaInfo-derived estimate."""
    if cli.duration and int(str(cli.duration)) > 0:
        return int(str(cli.duration))
    video = mediainfo.get_tracks(
        os.path.join(cli.toolset_dir, "mediainfo"), cli.input, ["Video"]
    ).get("Video")
    if not video:
        raise RuntimeError(
            "MediaInfo returned no Video track; cannot determine source frame count."
        )
    frame_count = mediainfo.get_spec(video, "FrameCount")
    if not frame_count:
        raise RuntimeError(
            "MediaInfo returned no FrameCount; cannot determine source frame count. "
            "Pass an explicit --duration."
        )
    return int(frame_count) - cli.start


def aggregate_max_cll(values):
    """Element-wise max over a list of 'MaxCLL,MaxFALL' strings -> one title-wide
    'MaxCLL,MaxFALL'. L6 content-light-level must describe the whole stream, so
    the final postproc pass gets the max across every chunk, not a per-chunk value."""
    max_cll = max(int(v.split(",")[0]) for v in values)
    max_fall = max(int(v.split(",")[1]) for v in values)
    return f"{max_cll},{max_fall}"


def concat_files(out_path, *in_paths):
    """Binary-concatenate in_paths (in order) into out_path, matching the Dolby
    chunked reference's Concatenate_chunk_files. Closed-GOP IDR-led HEVC chunks
    byte-append into one conformant stream (proven: independent x265 chunks with
    --no-open-gop/--repeat-headers concat to the exact combined frame count)."""
    with open(out_path, "wb") as out_file:
        for path in in_paths:
            with open(path, "rb") as f:
                shutil.copyfileobj(f, out_file)
    return out_path


def probe_frame_count(ffmpeg, hevc_path):
    """Decode a raw HEVC elementary stream to null and return the decoded frame
    count (last 'frame=' line ffmpeg writes to stderr). A hard seam-alignment
    check: a concat whose count != the source total means a chunk boundary slipped."""
    proc = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-nostdin",
            "-f",
            "hevc",
            "-i",
            hevc_path,
            "-f",
            "null",
            "-",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    matches = re.findall(r"frame=\s*(\d+)", proc.stderr.decode(errors="ignore"))
    return int(matches[-1]) if matches else -1


# -----------------------------------------------------------------------
# BL/EL STRUCTURE PARITY VERIFICATION
#
# Frame-COUNT equality is necessary but not sufficient: vesmux pairs the
# layers by stream order, so both bitstreams must also carry the identical
# per-picture slice-type sequence in decode order (see the STRUCTURE PARITY
# note above COMMON_X265_FLAGS). These helpers parse an Annex-B HEVC stream
# streaming-ly (bounded memory) and abort a run whose layers diverge -- at
# encode time, instead of as player-side dropped frames.
# -----------------------------------------------------------------------


def _iter_annexb_nals(path, block_size=8 * 1024 * 1024):
    """Yield complete Annex-B NAL payloads (NAL header included, start codes
    excluded) from path without loading the whole file into memory. Handles
    3-byte and 4-byte start codes; the NAL begun by the final start code is
    held back until its end is known (or EOF)."""
    SC3 = b"\x00\x00\x01"
    buf = bytearray()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(block_size)
            if chunk:
                buf += chunk
            # Locate every complete start code: [00] 00 00 01 preferred over
            # its inner 00 00 01 suffix (same rule as split_el_rpu).
            starts = []  # (payload_start_of_prior_nal_end...) -> (sc_start, payload_start)
            pos = 0
            n = len(buf)
            while True:
                idx = buf.find(SC3, pos)
                if idx == -1 or idx + 3 > n:
                    break
                if idx > 0 and buf[idx - 1] == 0:
                    sc_start = idx - 1
                else:
                    sc_start = idx
                starts.append((sc_start, idx + 3))
                pos = idx + 3
            for k in range(len(starts) - 1):
                payload = bytes(buf[starts[k][1] : starts[k + 1][0]])
                if payload:
                    yield payload
            if not chunk:
                if starts and len(buf) > starts[-1][1]:
                    yield bytes(buf[starts[-1][1] :])
                return
            if starts:
                del buf[: starts[-1][0]]
            elif len(buf) > 3:
                del buf[: len(buf) - 3]


def _ue_bits(data, bitpos):
    """Read one Exp-Golomb ue(v) from data starting at bitpos; returns (value, new_pos)."""
    zeros = 0
    n = len(data) * 8
    while bitpos < n and not ((data[bitpos >> 3] >> (7 - (bitpos & 7))) & 1):
        zeros += 1
        bitpos += 1
        if zeros > 32:
            raise ValueError("invalid Exp-Golomb prefix")
    bitpos += 1  # leading 1
    val = 0
    for _ in range(zeros):
        val = (val << 1) | ((data[bitpos >> 3] >> (7 - (bitpos & 7))) & 1)
        bitpos += 1
    return ((1 << zeros) - 1) + val, bitpos


def _unescape_rbsp(raw):
    """Remove emulation-prevention bytes (00 00 03 -> 00 00)."""
    out = bytearray()
    i = 0
    n = len(raw)
    while i < n:
        if i + 2 < n and raw[i] == 0 and raw[i + 1] == 0 and raw[i + 2] == 3:
            out += b"\x00\x00"
            i += 3
        else:
            out.append(raw[i])
            i += 1
    return bytes(out)


_SLICE_TYPE_CHAR = {0: "B", 1: "P", 2: "I"}


def hevc_picture_slice_types(path):
    """Ordered primary slice types ('I'/'P'/'B') of every picture in an
    Annex-B HEVC stream, in stream (decode) order.

    One entry per first slice segment (first_slice_segment_in_pic_flag=1);
    dependent/continuation slices are ignored. Raises RuntimeError when no
    VCL NAL is found (not an HEVC ES / wrong file)."""
    types = []
    for nal in _iter_annexb_nals(path):
        if len(nal) < 3:
            continue
        nal_type = (nal[0] >> 1) & 0x3F
        if not (0 <= nal_type <= 9 or 16 <= nal_type <= 23):
            continue  # non-VCL (AUD/SPS/PPS/SEI/RPU/...)
        body = _unescape_rbsp(nal[2 : min(len(nal), 256)])
        try:
            first = (body[0] >> 7) & 1
            bitpos = 1
            if 16 <= nal_type <= 23:  # IRAP: no_output_of_prior_pics_flag
                bitpos += 1
            _, bitpos = _ue_bits(body, bitpos)  # slice_pic_parameter_set_id
            if not first:
                continue  # continuation slice: same picture
            stype, _ = _ue_bits(body, bitpos)
        except (IndexError, ValueError):
            raise RuntimeError(
                f"Malformed slice header while parsing {path}; cannot verify "
                "BL/EL structure parity."
            )
        char = _SLICE_TYPE_CHAR.get(stype)
        if char is None:
            raise RuntimeError(
                f"Unknown slice_type {stype} in {path}; cannot verify "
                "BL/EL structure parity."
            )
        types.append(char)
    if not types:
        raise RuntimeError(f"No VCL pictures found in {path}.")
    return types


def verify_structure_parity(bl_hevc_path, el_hevc_path, context=""):
    """Hard gate after every dual-layer encode: the BL and EL bitstreams must
    carry IDENTICAL per-picture slice-type sequences (decode order), because
    dee_dv_vesmux interleaves them picture-for-picture in stream order and
    any divergence ships EL pictures under the wrong PTS ('Dropped unpaired
    BL/EL frame' at playback). Frame-count checks cannot catch this; only a
    structural comparison can."""
    where = f" ({context})" if context else ""
    bl_types = hevc_picture_slice_types(bl_hevc_path)
    el_types = hevc_picture_slice_types(el_hevc_path)
    if len(bl_types) != len(el_types):
        log().error(
            f"BL/EL structure mismatch{where}: {len(bl_types)} BL pictures vs "
            f"{len(el_types)} EL pictures -- layers cannot be interleaved "
            "picture-for-picture."
        )
    for i, (b, e) in enumerate(zip(bl_types, el_types)):
        if b != e:
            log().error(
                f"BL/EL structure mismatch{where}: decode-order layout diverges "
                f"at picture {i} (BL={b}, EL={e}). The EL encode did not follow "
                "the same fixed GOP layout as the BL (--b-adapt 0 violated?) -- "
                "vesmux would ship mispaired layers."
            )
    log().info(
        f"BL/EL structure parity OK{where}: {len(bl_types)} pictures, identical "
        "decode-order layout."
    )


def run_chunked(cli, info, total_frames):
    """Disk-bounded variant of run(): process the clip in fixed-size frame chunks
    so peak scratch is one chunk's raw intermediates (~85 GiB @ 2880 frames)
    instead of the whole clip (~3.4 TB even with mid-run cleanup).

    Phase A materializes each chunk's raw BL/EL, encodes both layers with the
    external x265, and deletes the raw the moment its encoder finishes -- keeping
    only the small compressed BL/EL/RPU per chunk. Phase B (compressed only)
    vesmuxes each chunk EL+RPU (Dolby never concatenates raw RPU -- it muxes per
    chunk then concatenates the muxed streams), byte-concatenates the muxed EL
    chunks and the BL chunks, and runs the reference workflow's single final
    dv_md_postproc pass over the whole stream, injecting the title-wide MaxCLL."""
    gop_size = info["gop_size"]
    chunks = compute_chunks(cli.start, total_frames, gop_size, cli.chunk)
    bl_w, bl_h = (int(x) for x in BL_RESOLUTION.split("x"))
    el_w, el_h = (int(x) for x in EL_RESOLUTION.split("x"))
    frame_bytes_bl = (
        bl_w * bl_h * 3
    )  # yuv420p10le: 2 bytes/sample, 1.5 samples/px -> 3 B/px
    frame_bytes_el = el_w * el_h * 3
    target_nits = use_case_to_target_nits(cli.use_case)
    log().info(
        f"Chunked mode: {len(chunks)} chunk(s) of up to {cli.chunk} frames over "
        f"{total_frames} frames from start={cli.start} (GOP={gop_size})."
    )

    state = resume_or_new_state(cli, info, total_frames, chunks)
    # Overwrite any rejected/mismatched checkpoint on disk NOW: otherwise a
    # crash before the first chunk completes would resurrect the stale state
    # at the next start, re-prompting [R] into the same zero-progress loop.
    save_resume_state(state)
    if state["master_display"] and not cli.master_display:
        cli.master_display = state["master_display"]
        log().info(
            f'Restored derived --master-display "{cli.master_display}" from checkpoint.'
        )
    if state["max_cll"] and not cli.max_cll:
        cli.max_cll = state["max_cll"]
        log().info(f'Restored derived --max-cll "{cli.max_cll}" from checkpoint.')
    skip_a, skip_b, mux_all_ok = plan_reuse(state, chunks)
    start_pause_watcher()  # chunked runs checkpoint, so Shift+P pause is resumable

    bl_hevc_chunks, el_hevc_chunks, rpu_chunks = [], [], []

    # ---- Phase A: per-chunk raw production (disk-bounded) ----
    for idx, (c_start, c_len) in enumerate(chunks):
        tag = f"_c{idx}"

        # skip_b alone is enough to skip Phase A: after a Phase B crash the
        # chunk's el_encoded*/rpu* were already folded into muxed{tag}.hevc and
        # deleted, so skip_a can never be true for a muxed chunk -- but its
        # bl_encoded*.hevc (needed for the final BL concat) and muxed stream
        # survived, and Phase B's reuse branch never reopens el/rpu. Assumes
        # bl_encoded{tag}.hevc still exists whenever skip_b is True (it is only
        # deleted at the very end, after the deliverables are written).
        if skip_a[idx] or skip_b[idx]:
            log().info(
                f"--- Chunk {idx + 1}/{len(chunks)}: frames [{c_start}, {c_start + c_len}) "
                f"reused from checkpoint ({'encoded' if skip_a[idx] else 'muxed'}) ---"
            )
            bl_hevc_chunks.append(f"bl_encoded{tag}.hevc")
            el_hevc_chunks.append(f"el_encoded{tag}.hevc")
            rpu_chunks.append(f"rpu{tag}.bin")
            continue
        # Chunk boundary: every finished chunk is checkpointed, nothing is
        # in-flight -- the first safe point to honor a Shift+P pause.
        check_pause(state)
        state["chunks"].pop(str(idx), None)  # re-encoding: drop any stale phase flags
        state["xml_cll"].pop(str(idx), None)
        state["measured_cll"].pop(str(idx), None)

        log().info(
            f"--- Chunk {idx + 1}/{len(chunks)}: frames [{c_start}, {c_start + c_len}) "
            f"({c_len} frames) ---"
        )

        bl_raw, bl_md = stage_bl_raw(cli, info, tag=tag, start=c_start, duration=c_len)
        actual = os.path.getsize(fc().get_temp_file(bl_raw))
        if actual != c_len * frame_bytes_bl:
            log().error(
                f"Chunk {idx}: BL raw is {actual} B, expected {c_len * frame_bytes_bl} B "
                f"({c_len} frames x {frame_bytes_bl} B/frame). Frame window misaligned."
            )
            raise RuntimeError(
                f"Chunk {idx}: BL raw frame count does not match the planned window "
                f"({actual // frame_bytes_bl} frames, expected {c_len}). Aborting to "
                f"avoid a misaligned BL/EL stream."
            )

        parsed_md = dv.parse_hdr_md(fc().get_temp_file(bl_md))
        state["xml_cll"][str(idx)] = dv.hdr_md_max_cll(parsed_md)
        if not cli.master_display:
            cli.master_display = force_master_display_luminance(
                dv.hdr_md_to_master_display(parsed_md), target_nits=target_nits
            )
        if not cli.max_cll:
            cli.max_cll = dv.hdr_md_max_cll(parsed_md)
        if idx == 0:
            log().info(
                f'Derived --master-display "{cli.master_display}" '
                f'--max-cll "{cli.max_cll}" from chunk 0 metadata (x265 SEI seed; '
                f"final L6 re-injected globally in Phase B)."
            )

        # Seed this chunk's x265 --max-cll (the IDR SEIs) with the running measured
        # max instead of the source XML's 0,0 placeholder, so chunk IDRs stop
        # signalling 0,0 between encode and the final global L6 patch. Chunk 0's BL
        # still uses the XML seed -- nothing has been measured before it is encoded.
        measured_so_far = [
            state["measured_cll"][str(i)]
            for i in range(idx)
            if str(i) in state["measured_cll"]
        ]
        seed_cll = (
            aggregate_max_cll(measured_so_far) if measured_so_far else cli.max_cll
        )
        if idx > 0 and seed_cll != cli.max_cll:
            log().info(
                f"Chunk {idx}: seeding x265 --max-cll {seed_cll} "
                f"(measured running max) instead of XML seed {cli.max_cll}."
            )

        # concat_flag=True for non-first chunks: x265 sets concatenation_flag=1
        # in the buffering period SEI at POC 0, signaling this AU is NOT the
        # first in a concatenation. Chunk 0 gets concat_flag=False (default
        # concatenation_flag=0 = this IS the first AU). Prevents JRVR dropping
        # unpaired BL/EL frames at chunk boundaries.
        bl_hevc = stage_encode_bl(
            cli,
            info,
            fc().get_temp_file(bl_raw),
            tag=tag,
            cll_seed=seed_cll,
            concat_flag=(idx > 0),
        )
        cleanup_intermediates(cli, bl_raw)  # raw 4K BL yuv, only consumer was encode_bl

        # Decode the RAW x265 BL: MaxCLL/L6 is SEI-only, so decoded pixels are
        # identical to the final postproc'd BL -- this is exactly what Dolby's
        # chunked Decode_bl_hevc does.
        bl_decoded = stage_decode_bl(cli, bl_hevc, tag=tag)

        # Measure real MaxCLL/MaxFALL from the decoded BL pixels now, while it's on
        # disk -- the source XML L6 is a 0,0 placeholder, so this is the only place
        # a true content-light-level exists. Reuses this decode; no extra full pass.
        measured = stage_measure_cll(
            cli, bl_decoded, info, tag=tag, max_nits=target_nits, max_workers=4
        )
        if measured is not None:
            state["measured_cll"][str(idx)] = measured

        el_raw, rpu = stage_el_raw_rpu(
            cli, info, bl_decoded, tag=tag, start=c_start, duration=c_len
        )
        actual_el = os.path.getsize(fc().get_temp_file(el_raw))
        if actual_el != c_len * frame_bytes_el:
            log().error(
                f"Chunk {idx}: EL raw is {actual_el} B, expected {c_len * frame_bytes_el} B. "
                f"EL frame count does not match the decoded BL."
            )
            raise RuntimeError(
                f"Chunk {idx}: EL raw frame count ({actual_el // frame_bytes_el}) does "
                f"not equal the BL frame count ({c_len}). Aborting to avoid a "
                f"misaligned BL/EL stream."
            )
        cleanup_intermediates(
            cli, bl_decoded
        )  # decoded 4K BL yuv, only consumer was el_raw_rpu

        el_hevc = stage_encode_el(
            cli, info, fc().get_temp_file(el_raw), tag=tag, concat_flag=(idx > 0)
        )
        # vesmux pairs BL/EL by stream order -- abort now if the two encodes
        # disagree on per-picture layout (cheaper than a broken deliverable).
        verify_structure_parity(
            fc().get_temp_file(bl_hevc),
            fc().get_temp_file(el_hevc),
            context=f"chunk {idx}",
        )
        cleanup_intermediates(
            cli, el_raw, bl_md
        )  # raw EL yuv + md folded into el_hevc/max_cll

        bl_hevc_chunks.append(bl_hevc)
        el_hevc_chunks.append(el_hevc)
        rpu_chunks.append(rpu)

        state["chunks"][str(idx)] = {"phase_a": True}
        state["master_display"] = cli.master_display
        state["max_cll"] = cli.max_cll
        save_resume_state(state)

    # ---- Phase B: global assembly (compressed streams only) ----
    # Prefer the measured per-chunk values (real pixel light level) over the XML
    # seed. Fall back to the XML-derived values only if every measurement failed.
    max_cll_values = [
        state["xml_cll"][str(i)]
        for i in range(len(chunks))
        if str(i) in state["xml_cll"]
    ]
    measured_cll_values = [
        state["measured_cll"][str(i)]
        for i in range(len(chunks))
        if str(i) in state["measured_cll"]
    ]
    if measured_cll_values:
        global_max_cll = aggregate_max_cll(measured_cll_values)
        log().info(
            f"Global measured MaxCLL across {len(measured_cll_values)} chunk(s): "
            f"{global_max_cll} (from BL pixels; source XML L6 was {max_cll_values[0]})."
        )
    else:
        global_max_cll = aggregate_max_cll(max_cll_values)
        log().warning(
            f"No MaxCLL measurement succeeded; falling back to source XML L6: "
            f"{global_max_cll}."
        )

    if global_max_cll == "0,0":
        log().warning(
            "Fallback MaxCLL resolved to the source XML's 0,0 placeholder; "
            "passing None to postproc so it uses its 'auto' default instead "
            "of baking in an explicit 0,0."
        )
        postproc_max_cll = None
    else:
        postproc_max_cll = global_max_cll

    muxed_chunks = []
    for idx in range(len(chunks)):
        tag = f"_c{idx}"
        if skip_b[idx]:
            log().info(
                f"Chunk {idx + 1}/{len(chunks)}: muxed EL+RPU stream reused "
                f"from checkpoint."
            )
            muxed_chunks.append(f"muxed{tag}.hevc")
            continue
        # Phase-B chunk boundary: previous chunk's phase_b flag is already
        # checkpointed and its inputs are still reusable -- safe to pause.
        check_pause(state)
        muxed = stage_vesmux(cli, el_hevc_chunks[idx], rpu_chunks[idx], tag=tag)
        # Checkpoint BEFORE deleting the encoded inputs it supersedes: a crash
        # between the two would otherwise leave the chunk with neither its
        # Phase-A artifacts nor a phase_b flag, forcing a full re-encode.
        # bl_encoded is NOT deleted here -- the final md_postproc pass takes the
        # concatenated BL as input-bl, so it must survive until the very end.
        state["chunks"].setdefault(str(idx), {"phase_a": True})["phase_b"] = True
        save_resume_state(state)
        cleanup_intermediates(
            cli, el_hevc_chunks[idx], rpu_chunks[idx]
        )  # folded into muxed
        muxed_chunks.append(muxed)

    # Reference md_postproc takes the whole BL as input-bl: byte-concatenate the
    # per-chunk BL encodes (closed-GOP IDR-led chunks, same as the EL concat).
    bl_all = fc().register_temp_file("bl_all.hevc")
    concat_files(bl_all, *(fc().get_temp_file(b) for b in bl_hevc_chunks))

    if mux_all_ok:
        muxed_all = fc().get_temp_file("muxed_all.hevc")
        log().info("Concatenated stream reused from checkpoint.")
    else:
        muxed_all = fc().register_temp_file("muxed_all.hevc")
        concat_files(muxed_all, *(fc().get_temp_file(m) for m in muxed_chunks))
        state["muxed_all"] = True
        save_resume_state(state)
        cleanup_intermediates(
            cli, *muxed_chunks
        )  # per-chunk muxed folded into muxed_all

    # The reference workflow's single dv_md_postproc pass: muxed EL+RPU + BL in,
    # post-processed EL VES and BL out, title-wide MaxCLL injected. Then the
    # final interleave muxes BL+EL+RPU into the combined dual-layer P7 stream.
    final_output, bl_out = stage_postproc_final(
        cli, muxed_all, bl_all, max_cll=postproc_max_cll
    )
    interleaved = stage_vesmux_interleave(cli, bl_out, final_output)
    # muxed_all/bl_all deliberately NOT cleaned up yet: they're the only resumable
    # artifacts left at this point (per-chunk muxed + EL/RPU are gone), so they
    # must survive a crash inside the final postproc/interleave/verify/move.
    # Deleted at the very end with the checkpoint, once the deliverables are on
    # disk.

    # Secondary integrity check. The exact per-chunk raw-size asserts above
    # already prove each chunk carries its c_len frames, and compute_chunks
    # partitions the range exactly, so frame count into the encoders is provably
    # correct -- this decode is a belt-and-suspenders backstop only. Prevention
    # (measured_frame_count driving the EL) is the primary defense; this path
    # should never fire in practice. On a total mismatch, ABORT and PRESERVE the
    # interleaved artifact so it can be inspected, rather than writing a provably
    # broken stream to --output or silently deleting the evidence.

    if cli.skip_probe:
        log().info("Skipping final-stream frame-count probe (--skip-probe).")
    else:
        decoded_frames = probe_frame_count(cli.ffmpeg, fc().get_temp_file(interleaved))
        if decoded_frames in (total_frames, 2 * total_frames):
            log().info(
                f"Final-stream integrity OK: decoded {decoded_frames} frames "
                f"(source total {total_frames}; a P7 BL+EL stream may tally either "
                f"{total_frames} or {2 * total_frames})."
            )
        else:
            log().error(
                f"Final stream decoded {decoded_frames} frames; expected {total_frames} "
                f"(BL-only) or {2 * total_frames} (BL+EL). BL/EL misaligned -- "
                f"aborting and preserving {interleaved} for inspection."
            )
            raise RuntimeError(
                f"Final stream BL/EL frame count mismatch: decoded {decoded_frames}, "
                f"expected {total_frames} or {2 * total_frames}."
            )

    shutil.move(fc().get_temp_file(interleaved), fc().register_file(cli.output))
    log().info(f"Wrote combined BL+EL+RPU elementary stream: {cli.output}")

    if cli.output_bl:
        shutil.move(fc().get_temp_file(bl_out), fc().register_file(cli.output_bl))
        log().info(f"Wrote standalone BL elementary stream: {cli.output_bl}")
    cleanup_intermediates(cli, final_output, bl_out, *bl_hevc_chunks, muxed_all, bl_all)

    # Deliverables are on disk: the run is no longer resumable-worthy. Drop the
    # checkpoint so the work dir is cleaned up normally and never offered for
    # resume again.
    with contextlib.suppress(OSError):
        os.remove(fc().get_temp_file(RESUME_STATE_NAME))


def run(cli):
    info = dv.get_input_info(
        cli.input,
        cli.input_format,
        os.path.join(cli.toolset_dir, "mediainfo"),
        os.path.join(cli.toolset_dir, "dee_dv_parse_mezz"),
        cli.print_all,
        cli.license,
    )
    if info is None:
        raise RuntimeError("Failed to obtain input info; check --input-format.")
    cli.start, cli.end, cli.duration = dv.reconfigure_start_end_duration(
        cli.parser.get_default("start"),
        cli.parser.get_default("end"),
        cli.parser.get_default("duration"),
        cli.start,
        cli.end,
        cli.duration,
        info["frame_rate"],
    )
    info["gop_size"] = get_gop_size(info["frame_rate"])

    log().info(
        f"Source: {info['input_resolution']} @ {info['frame_rate']}fps, "
        f"GOP={info['gop_size']}, use-case={cli.use_case}"
    )

    total_frames = get_total_frames(cli, info)
    if total_frames <= 0:
        log().error(
            f"Nothing to encode: {total_frames} frames remain at start={cli.start} "
            "(--start past end of source?)."
        )

    target_nits = use_case_to_target_nits(cli.use_case)

    # Test mode: run exactly ONE chunk through the full pipeline (BL raw -> x265
    # BL -> decode -> measure CLL -> EL raw+RPU -> x265 EL -> vesmux EL+RPU ->
    # -> final postproc -> deliverables) and stop. Uses --chunk if given, else
    # the auto-chunk size (floored at 2*GOP). total_frames is capped to one chunk
    # so the chunked path produces a single chunk end-to-end.
    if cli.test:
        if not cli.chunk:
            cli.chunk = (
                auto_chunk_size(cli.target_chunk_frames, info["gop_size"], total_frames)
                or 2 * info["gop_size"]
            )
        total_frames = min(total_frames, cli.chunk)
        log().info(
            f"Test mode: processing one chunk of {total_frames} frames end-to-end "
            f"(start={cli.start}, chunk={cli.chunk})."
        )

    # Auto-chunk when the user didn't pass an explicit --chunk: bounds peak scratch
    # disk without needing the flag every run. Explicit --chunk always wins.
    if not cli.chunk and cli.auto_chunk:
        cli.chunk = auto_chunk_size(
            cli.target_chunk_frames, info["gop_size"], total_frames
        )
        if cli.chunk:
            log().info(
                f"Auto-chunk: {cli.chunk} frames/chunk "
                f"(target {cli.target_chunk_frames}, GOP-aligned to {info['gop_size']})."
            )
        else:
            log().info(
                f"Auto-chunk: clip ({total_frames} frames) is shorter than 2*GOP "
                f"({2 * info['gop_size']}); running single-shot."
            )

    if cli.chunk:
        if cli.chunk < 2 * info["gop_size"]:
            log().error(
                f"--chunk {cli.chunk} is smaller than 2*GOP ({2 * info['gop_size']}); "
                f"chunks must span >= 2 closed GOPs for conformant concatenation."
            )
        return run_chunked(cli, info, total_frames)

    # Single-shot runs have no checkpoints: if a resumed work dir carried one
    # (e.g. the interrupted run was chunked but this one isn't), drop it so the
    # failure-preservation logic doesn't hoard multi-TB single-shot raws.
    stale_state = fc().get_temp_file(RESUME_STATE_NAME)
    if os.path.isfile(stale_state):
        log().warning(
            "Single-shot (non-chunked) runs cannot resume; removing the leftover "
            "checkpoint -- previous chunked artifacts in this work dir are ignored."
        )
        os.remove(stale_state)

    bl_raw, bl_md = stage_bl_raw(cli, info)

    # Single-shot counterpart of the chunked raw-size asserts: clamp the frame
    # count to what dee_dv_cm actually wrote (MediaInfo FrameCount can drift by
    # a frame). Clamping — not aborting — is correct here: stage_el_raw_rpu
    # then passes a duration matching the measured BL, which is its own
    # invariant, and every downstream consumer uses this same total_frames.
    bl_w, bl_h = (int(x) for x in BL_RESOLUTION.split("x"))
    frame_bytes_bl = bl_w * bl_h * 3  # yuv420p10le: 2 B/sample x 1.5 samples/px
    measured_bl_frames = os.path.getsize(fc().get_temp_file(bl_raw)) // frame_bytes_bl
    if measured_bl_frames != total_frames:
        log().warning(
            f"BL raw holds {measured_bl_frames} frames, planned {total_frames}; "
            "using the measured count to keep BL/EL aligned."
        )
        total_frames = measured_bl_frames

    # if no explicit master-display/max-cll given, derive them from the
    # SAME parsed source metadata dee_dv_cm just wrote -- avoids any
    # transcription mismatch between what you typed and what the mezz says.
    if not cli.master_display or not cli.max_cll:
        parsed_md = dv.parse_hdr_md(fc().get_temp_file(bl_md))
        if not cli.master_display:
            cli.master_display = force_master_display_luminance(
                dv.hdr_md_to_master_display(parsed_md), target_nits=target_nits
            )
        if not cli.max_cll:
            cli.max_cll = dv.hdr_md_max_cll(parsed_md)
        log().info(
            f'Derived --master-display "{cli.master_display}" --max-cll "{cli.max_cll}" from source metadata.'
        )

    bl_hevc = stage_encode_bl(cli, info, fc().get_temp_file(bl_raw))
    cleanup_intermediates(cli, bl_raw)  # ~2.7TB raw BL yuv, only consumer was encode_bl

    # Decode the RAW x265 BL first (MaxCLL/L6 is SEI-only, so its pixels equal the
    # postproc'd BL's) so we can measure real content light level BEFORE the final
    # md_postproc bakes the L6 in -- otherwise postproc would inject the 0,0 source
    # placeholder. This single decode feeds both the measurement and the EL ref.
    bl_decoded = stage_decode_bl(cli, bl_hevc)

    measured = stage_measure_cll(
        cli, bl_decoded, info, max_nits=target_nits, max_workers=4
    )
    max_cll_override = measured if measured is not None else None
    if measured is None:
        log().warning(
            "No MaxCLL measurement succeeded; L6 falls back to the postproc "
            '"auto" default (highest values found in the bitstream).'
        )

    el_raw, rpu = stage_el_raw_rpu(
        cli, info, bl_decoded, start=cli.start, duration=total_frames
    )
    cleanup_intermediates(cli, bl_decoded, bl_md)  # decoded BL yuv + md; consumers done

    el_hevc = stage_encode_el(cli, info, fc().get_temp_file(el_raw))
    # Same stream-order pairing gate as the chunked path (see STRUCTURE PARITY).
    verify_structure_parity(
        fc().get_temp_file(bl_hevc), fc().get_temp_file(el_hevc)
    )
    cleanup_intermediates(
        cli, el_raw
    )  # ~0.68TB raw EL yuv, only consumer was encode_el

    # Reference workflow order: vesmux EL+RPU only, then one dv_md_postproc pass
    # post-processes the muxed EL against the BL (input-bl), then the final
    # interleave muxes BL+EL+RPU into the combined dual-layer P7 stream.
    muxed = stage_vesmux(cli, el_hevc, rpu)
    cleanup_intermediates(cli, el_hevc, rpu)  # EL stream + RPU folded into muxed

    final_output, bl_out = stage_postproc_final(
        cli, muxed, bl_hevc, max_cll=max_cll_override
    )
    interleaved = stage_vesmux_interleave(cli, bl_out, final_output)
    cleanup_intermediates(cli, muxed, bl_hevc)  # both folded into the final outputs

    shutil.move(fc().get_temp_file(interleaved), fc().register_file(cli.output))
    log().info(f"Wrote combined BL+EL+RPU elementary stream: {cli.output}")

    if cli.output_bl:
        shutil.move(fc().get_temp_file(bl_out), fc().register_file(cli.output_bl))
        log().info(f"Wrote standalone BL elementary stream: {cli.output_bl}")
    cleanup_intermediates(cli, final_output, bl_out)  # intermediates of the interleave


def init_cli():
    cli_instance = Cli(
        "DV Profile 7 encode using an external (patman) x265 for BL and EL.",
        needs_license=True,
        needs_concurency=False,
        needs_progress=False,
        needs_toolset_dir=True,
        needs_overwrite=True,
        needs_print_all=True,
        needs_temp_dir=True,
    )

    # Raw yuv/vpy/hevc intermediates default to G:\dv_temp instead of the
    # DEE install dir -- override any time with --temp-dir. Machines without
    # a G: drive fall back to %TEMP%\dv_temp instead of crashing at startup.
    default_temp_dir = r"G:\dv_temp"
    try:
        os.makedirs(default_temp_dir, exist_ok=True)
    except OSError:
        import tempfile

        default_temp_dir = os.path.join(tempfile.gettempdir(), "dv_temp")
        os.makedirs(default_temp_dir, exist_ok=True)
        print(
            f"NOTE: G:\\dv_temp unavailable on this machine; using "
            f"{default_temp_dir} for intermediates (--temp-dir to override)."
        )
    for action in cli_instance.parser._actions:
        if action.dest == "temp_dir":
            action.default = default_temp_dir

    cli_instance.add_option("--ffmpeg", help="FFmpeg executable.", default="ffmpeg")
    cli_instance.add_option(
        "--x265",
        help="External x265 executable (e.g. StaxRip x265-Mod-by-Patman x265.exe). "
        "Required, but may be supplied by the saved config instead of the CLI "
        "(see FIX #18 in main()).",
        required=False,
    )
    cli_instance.add_option(
        "--vs-lib",
        help="Path to VapourSynth's VSScript.dll, passed to x265 as --reader-options library=.",
        default=r"G:\2Stuff2Furious\StaxRip-v2.52.4-x64\Apps\FrameServer\VapourSynth\VSScript.dll",
        required=False,
    )
    cli_instance.add_option(
        "--raws-plugin",
        help="Path to vsrawsource.dll. StaxRip ships it outside the VS autoload path, so the generated .vpy LoadPlugin()s it explicitly for core.raws.Source().",
        default=r"G:\2Stuff2Furious\StaxRip-v2.52.4-x64\Apps\Plugins\VS\vsRawSource\vsrawsource.dll",
        required=False,
    )
    cli_instance.add_option(
        "--input-format",
        help='DEE input-format string, e.g. "prores_mov" (sidecar metadata goes in --input-metadata).',
        default="prores_mov",
    )
    cli_instance.add_option(
        "-i", "--input", help="Input ProRes 4444 XQ mezzanine file.", required=True
    )
    cli_instance.add_option(
        "-m",
        "--input-metadata",
        help="Resolve DoVi master metadata sidecar XML.",
        required=False,
    )
    cli_instance.add_option(
        "-o",
        "--output",
        help="Output combined BL+EL+RPU elementary stream (.hevc).",
        required=True,
    )
    cli_instance.add_option(
        "--output-bl",
        help="Optional: also save the standalone postproc'd BL elementary stream.",
        required=False,
    )
    cli_instance.add_option(
        "--use-case",
        help="Content mapping + EL type. Required, but may be supplied by the saved "
        "config instead of the CLI (see FIX #18 in main()).",
        choices=[
            "no_mapping_with_fel",
            "no_mapping_with_mel",
            "map_to_1000_nits_with_fel",
            "map_to_1000_nits_with_mel",
            "map_to_600_nits_with_fel",
        ],
        required=False,
    )
    cli_instance.add_option("--metadata-offset", type=int, default=0, required=False)
    cli_instance.add_option(
        "--chunk",
        type=int,
        default=0,
        required=False,
        help="Process the clip in fixed-size chunks of N frames (0 = auto/off). "
        "Bounds peak scratch disk to one chunk of raw yuv (~85 GiB at 2880) instead of "
        "materializing the whole clip (TBs). Must be >= 2*GOP. Explicit value overrides "
        "auto-chunking. Recommended: 2880 (120s @ 24fps).",
    )
    cli_instance.add_option(
        "--no-auto-chunk",
        dest="auto_chunk",
        action="store_false",
        default=True,
        help="Disable automatic chunking. By default, when --chunk is not given, the clip is "
        "chunked at the largest GOP-aligned size <= --target-chunk-frames (single-shot only "
        "if the whole clip is shorter than 2*GOP).",
    )
    cli_instance.add_option(
        "--target-chunk-frames",
        type=int,
        default=2880,
        required=False,
        help="Auto-chunk target size in frames (default 2880 = 120s @ 24fps). Actual chunk size "
        "is rounded down to a whole number of GOPs, floored at 2*GOP.",
    )
    cli_instance.add_option(
        "--test",
        dest="test",
        action="store_true",
        default=False,
        help="Test mode: process exactly one chunk fully (all stages through the "
        "final Profile-7 postproc and the output files), then stop. Uses --chunk "
        "if given, otherwise the auto-chunk size (min 2*GOP). Not saved to the "
        "config file.",
    )
    cli_instance.add_option(
        "--no-clean-temp",
        dest="clean_temp",
        action="store_false",
        default=True,
        help="Disable wiping the --temp-dir contents at startup. By default every tmp_* "
        "work-dir subfolder this script previously created inside --temp-dir is deleted "
        "before the run begins (suppressed by --keep-temp); other files/folders in "
        "--temp-dir are never touched.",
    )
    cli_instance.add_option(
        "--no-debug",
        dest="debug",
        action="store_false",
        default=True,
        help="Disable debug mode. Debug (default ON) streams every child process's full "
        "stdout/stderr live (equivalent to --print-all 1) and colors script log lines "
        "by severity (errors red, warnings yellow, infos cyan).",
    )
    cli_instance.add_option(
        "--no-config",
        dest="use_config",
        action="store_false",
        default=True,
        help="Skip loading/saving dv7_encode_config.json entirely (no startup prompt, "
        "no settings written at the end of the run).",
    )

    cli_instance.add_option(
        "--skip-probe",
        dest="skip_probe",
        action="store_true",
        default=False,
        help="Skip the final-stream frame-count decode/integrity probe (run_chunked "
        "only). Faster, but forgoes that belt-and-suspenders seam-alignment check.",
    )
    cli_instance.add_option("--start", default="0s", required=False)
    group = cli_instance.parser.add_mutually_exclusive_group()
    group.add_argument("--duration", default="-1", required=False)
    group.add_argument("--end", default="-1", required=False)
    cli_instance.add_option(
        "--master-display",
        help="x265 --master-display string. If omitted, derived from the source mezz.",
        required=False,
    )
    cli_instance.add_option(
        "--max-cll",
        help="x265 --max-cll string. If omitted, derived from the source mezz.",
        required=False,
    )
    cli_instance.add_option(
        "--vbv-maxrate", type=int, default=160000, help="BL x265 --vbv-maxrate (kb/s)."
    )
    cli_instance.add_option(
        "--vbv-bufsize", type=int, default=160000, help="BL x265 --vbv-bufsize (kb/s)."
    )
    cli_instance.add_option(
        "--el-vbv-maxrate",
        type=int,
        default=160000,
        help="EL x265 --vbv-maxrate (kb/s). Default 160000 is deliberately loose; "
        "Dolby's advisory EL is 14000 (FEL) / 500 (MEL) with vbv-bufsize 16500/550 -- "
        "pass e.g. 14000 for a reference-tight EL.",
    )
    cli_instance.add_option(
        "--el-vbv-bufsize",
        type=int,
        default=160000,
        help="EL x265 --vbv-bufsize (kb/s). See --el-vbv-maxrate for Dolby advisory values.",
    )
    cli_instance.add_option(
        "--nr",
        dest="nr",
        action="store_true",
        default=False,
        help="Enable BL noise reduction (--nr-inter 400 --nr-intra 100). Default OFF "
        "enable for noisy live-action sources.",
    )
    # Encoding profile: "animation" (Dolby reference animation tuning) or "live"
    # (live source tuning). Default animation; a startup prompt asks
    # interactively if --profile is not given on the CLI.
    cli_instance.add_option(
        "--profile",
        choices=["animation", "live"],
        default="animation",
        required=False,
        help="x265 encoding profile: [A]nimation (Dolby reference, default) or "
        "[L]ive (real-time/live tuning). If omitted on the CLI and stdin is a tty, "
        "a startup prompt asks you to choose. Saved to / restored from config.",
    )
    cli_instance.parse()
    cli_instance.check_file_write(cli_instance.output)
    if cli_instance.output_bl:
        cli_instance.check_file_write(cli_instance.output_bl)
    # --input must exist before anything else runs; --input-metadata is
    # optional but must exist when given. (vs_lib/raws_plugin are validated in
    # main() AFTER config load, so a saved config can supply their paths.)
    cli_instance.check_file_read(cli_instance.input)
    if cli_instance.input_metadata:
        cli_instance.check_file_read(cli_instance.input_metadata)
    return cli_instance


def clean_temp_dir(temp_dir, preserve=None):
    """Wipe only this script's own tmp_* work-dir subfolders inside temp_dir
    before the run starts, so leftovers from crashed/killed runs never
    accumulate -- never touches other files/folders in temp_dir (see FIX #10
    above). Removes CONTENTS, not temp_dir itself (init_cli just makedirs'd
    the root and FileCtrl mkdtemp's a fresh tmp_* inside it next).

    preserve: absolute path of a single tmp_* entry to keep -- the
    interrupted work dir being resumed. Every OTHER tmp_* subfolder is still
    wiped as before; non-tmp_* entries were never touched."""
    if not os.path.isdir(temp_dir):
        return
    removed = 0
    for entry in os.listdir(temp_dir):
        path = os.path.join(temp_dir, entry)
        if preserve and os.path.abspath(path) == os.path.abspath(preserve):
            continue
        if not (entry.startswith("tmp_") and os.path.isdir(path)):
            continue
        try:
            shutil.rmtree(path)
            removed += 1
        except OSError as e:
            log().info(f"Could not remove {path}: {e}")
    log().info(
        f"Cleaned temp-dir {temp_dir}: removed {removed} tmp_* work "
        f"subfolder{'s' if removed != 1 else ''} before start."
        + (f" Preserved resume work dir {preserve}." if preserve else "")
    )


def main():
    # Pre-declared so the exception handlers can reference it safely even if
    # init_cli() itself fails/interrupts (narrowed with `is not None` there).
    cli = None
    try:
        # ColorLogger from the start: set_logger() is a strict singleton (raises
        # on a second call), so the logger cannot be swapped after parsing.
        # Color degrades to plain output without colorama; --no-debug only
        # drops the child-process verbosity, not the coloring.
        set_logger(ColorLogger())
        cli = init_cli()
        if cli.use_config:
            load_config_if_confirmed(cli)
        # Validated here (not in init_cli) so a saved config can supply these
        # paths; without this ordering the hardcoded StaxRip defaults would
        # abort machines that rely on the config for them.
        cli.check_file_read(cli.vs_lib)
        cli.check_file_read(cli.raws_plugin)
        if not _HAS_NUMPY:
            print(
                "ERROR: numpy is required for MaxCLL/MaxFALL measurement "
                "(install it with: pip install numpy)."
            )
            sys.exit(1)
        if not cli.x265:
            print(
                "ERROR: --x265 is required (pass it on the command line, or "
                f"save it to the config at {CONFIG_PATH} from a prior "
                "interactive run; configs are not loaded in non-interactive "
                "runs)."
            )
            sys.exit(1)
        if not cli.use_case:
            print(
                "ERROR: --use-case is required (pass it on the command line, or "
                f"save it to the config at {CONFIG_PATH} from a prior "
                "interactive run; configs are not loaded in non-interactive "
                "runs)."
            )
            sys.exit(1)
        prompt_profile(cli)
        if cli.debug:
            # Debug mode (default on): full live stdout/stderr of every child
            # process, exactly as --print-all 1.
            cli.print_all = "all"
        if cli.master_display:
            # Config/CLI-supplied master-display goes through the same
            # use-case-derived luminance forcing as derived ones (derivation
            # paths force it again post-parse -- re-running the sub on an
            # already-forced string is a no-op). setattr() because
            # master_display is an argparse-namespace attr the type checker
            # can't see via Cli.__getattr__ (TYPE_CHECKING only).
            forced = force_master_display_luminance(
                cli.master_display,  # pyright: ignore[reportAttributeAccessIssue]
                target_nits=use_case_to_target_nits(cli.use_case),
            )
            cli.master_display = forced  # pyright: ignore[reportAttributeAccessIssue]
        # Ask about any interrupted run BEFORE the temp dir is cleared: [R]esume
        # adopts its work dir (and clean_temp_dir preserves it), [c]lear falls
        # through to the previous wipe-and-start-fresh behavior.
        resume_dir, resume_state = prompt_resume_or_clean(cli.temp_dir)
        setattr(cli, "resume_state", resume_state)  # noqa: B010  # argparse-namespace attr (see above)
        if cli.clean_temp and not cli.keep_temp:
            clean_temp_dir(cli.temp_dir, preserve=resume_dir)
        set_file_ctrl(
            ResumableFileCtrl(cli.temp_dir, cli.keep_temp, resume_dir=resume_dir)
        )
        set_multiproc(MultiProcess())
        sanity_check(cli)
        run(cli)
        fc().mark_run_complete()
        if cli.use_config:
            save_config(cli)
        log().execution_summary()
    except PauseRequested:
        # User-requested pause (Shift+P): checkpoint already saved by check_pause,
        # run_complete not set, so ResumableFileCtrl preserves the work dir. A
        # clean, deliberate stop -- not a failure.
        # Persist tuning chosen during this (interrupted) run too, matching
        # the successful-run path -- otherwise an interactive profile choice
        # is lost on every pause. (PauseRequested only originates inside
        # run(cli), so cli is always bound here; the locals() check exists
        # purely for the type checker.)
        if cli is not None and cli.use_config:
            save_config(cli)
        log().info(
            f"Paused. Progress checkpointed to {fc().get_temp_dir()}; "
            f"run the same command again and choose [R]esume to continue."
        )
        log().execution_summary()
        sys.exit(0)
    except KeyboardInterrupt:
        print("Interrupted by user.", file=sys.stderr)
        if cli is not None:
            log().execution_summary()
        sys.exit(130)
    except RuntimeError as err:
        # log().error() raises a bare RuntimeError after printing/queueing the
        # message itself; a RuntimeError with text comes from somewhere else
        # (e.g. common singleton guards) and would otherwise die silently.
        if str(err):
            print(f"ERROR: {err}", file=sys.stderr)
        log().execution_summary()
        sys.exit(1)


if __name__ == "__main__":
    main()

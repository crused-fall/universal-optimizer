r"""universal-optimizer: make PC games you own run faster, and prove it with numbers.

    .\bin\uo.cmd plan "<game>"
    # CPU and memory only
    .\bin\uo.cmd bench Game.exe -o runs/cpu.json
    # CPU and frame times with the pinned Windows collector
    .\bin\uo.cmd bench Game.exe --presentmon .local/tools/PresentMon-2.6.1-x64.exe --presentmon-sha256 809c339627136cb618b1c702a330045614d90bed42a9a4c74f0d817d8142845a --strict -o runs/base1.json
    # Import an existing CSV
    .\bin\uo.cmd bench --from-csv runs/capture.csv -o runs/import.json
    # Timed submissions, two independent rounds with separate raw data
    .\bin\uo.cmd record Game.exe --seconds 60 --rounds 2 --scene gameplay
    .\bin\uo.cmd compare runs/base1.json runs/base2.json
    .\bin\uo.cmd proc <pid>

Start with skills/optimize-any-game/SKILL.md.
"""

__version__ = "0.2.0"

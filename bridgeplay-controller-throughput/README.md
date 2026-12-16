# Bridgeplay controller throughput experiment

Apply `sdl2-usb-report-boundaries.patch` to SDL 2.32.10 **after** the SDL patches from Bridgeplay `v0.7.74`. Apply `winecx-input-throughput.patch` to WineCX `e0aa380`. Preserve Bridgeplay's other engine patches when building a test runtime.

The two patches let Wine batch SDL changes from the **same USB report** into one HID report; new USB reports remain separate. The Wine patch also avoids a zero-timeout wait after every interrupt-driven report. Enable the batching protocol in an isolated Wine runner with `TARANTULA_WINE_BATCH=1` and the standard `SDL_JOYSTICK_IOUSBXINPUT=1`.

The clean patches do not include the replay harness or USB/XInput logging. The benchmark used the same logic in an instrumented copy of SDL and a separate Wine runner. The patches have not been installed in the runner used by eFootball.

| Offline run | Ordered A transitions at XInput | USB-to-XInput p95 |
| --- | ---: | ---: |
| Original, 7,500 Hz replay | 25/40 | not paired |
| Same-report batching only, 7,500 Hz replay | 40/40 | 709.69 ms, growing |
| Both changes, 7,500 Hz replay | 40/40 | 2.27 ms |
| Both changes, 8,000 Hz replay, clean repeats | 40/40 per run | 2.17–2.49 ms |
| Both changes, physical Tarantula at 8,000 Hz / USB High Speed | 92/92 | 2.34 ms |

One earlier 8,000 Hz replay dropped 21 of 43,281 reports in the existing SDL input queue, although all button transitions remained visible. The physical run had one 39.03 ms observation at XInput startup; median age across the two halves was 1.72 and 1.77 ms. No eFootball match was tested with the candidate.

## eFootball Training

The candidate ran through `~/Library/Application Support/bridgeplay-tarantula-lab/training-launch` via eFootball's Steam Launch Options. It uses the lab runner and `/Volumes/External/SteamLibrary/steamapps/compatdata/1665460-tarantula-training/pfx`. The user reported stable, responsive controls in Training at 8,000 Hz. The first launch had a temporary black window before becoming playable. No Division match or controlled 1,000-vs-8,000 Hz in-game comparison was performed.

To return to the daily runner, exit eFootball and restore its Steam Launch Options to `BRIDGEPLAY_RAW_CONTROLLERS=1 BRIDGEPLAY_VSYNC=1 %command%`.

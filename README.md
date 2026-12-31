# GameDesk

CLI for switching monitors between the Mac mini and Lenovo, and for recording eFootball.
The Xiaomi A27Ui uses DDC; the Arzopa can use auto-switch when the source signal is released.
The everyday commands stay the same, with no manual SSH.

```sh
gamedesk lenovo    # Prepare the Lenovo output, then release the Arzopa signal from the Mac
gamedesk mac       # Connect the Arzopa on the Mac, then put the Windows display in standby
gamedesk status    # Service and agent connectivity, not the currently active monitor input
```

Installed Mac keyboard shortcuts:

| Shortcut | Key | Run Shell Script |
|---|---|---|
| GameDesk Mac | Control+Command+1 | `/Users/shariski/.local/bin/gamedesk mac` |
| GameDesk Lenovo | Control+Command+2 | `/Users/shariski/.local/bin/gamedesk lenovo` |

In Details in the Shortcuts app, enable **Use as Quick Action → Services Menu**
and disable **Provide Output**. On October 28, 2026, Lenovo had the key binding
but did not appear in the Services menu because Provide Output was enabled. Disabling it
made both shortcuts available and key presses reached the GameDesk broker again.
The binding stays the same; Option/Alt is not part of the stored combination.

Deskflow on the Mac uses `~/Library/Deskflow/Deskflow.conf`. For the Lenovo client
`[computer_DESKTOP-FHTLRP8]`, `modifierSuper=ctrl` and `modifierCtrl=super`
swap Command → Windows Ctrl and Control → Windows. The Mac computer mapping
stays as before. This change is applied to input through Deskflow;
the physical Lenovo keyboard is not remapped via the Windows registry. The backup before
the change is in `Deskflow.conf.before-modifier-swap-20261028` in the same directory.

The Mac shortcut exceptions on Lenovo are handled by `deskflow-switcher.exe` in
`%LOCALAPPDATA%\GameDesk`, launched automatically from the Startup shortcut
`GameDesk Deskflow Switcher.lnk`:

- Hold Command and press Tab: open the Windows app switcher; subsequent Tab presses move forward.
- While still holding Command after Tab, press backtick (**`**): move backward.
- Release Command: select the highlighted window and release the synthetic Alt.
- Escape cancels the switcher. Backtick without a Command+Tab session is not changed by the helper.
- The keyboard macro **LGui+LCtrl+LShift, tap 4**, followed by releasing all three, is translated
  to **Windows+Shift+S** to select a screenshot area and copy the result to the clipboard.
  After the base modifiers are swapped, that macro arrives as Ctrl+Win+Shift+4;
  without this exception Windows runs the app for taskbar slot 4 as administrator.
  The helper holds the digit 4 events including duplicates, sends Ctrl-up then taps S,
  and keeps Ctrl released until the macro releases Command.
  Ctrl is not restored in the middle of the macro because that can trigger an administrator shortcut.
  If the user keeps holding Command and continues to another combination, Ctrl is only
  restored before the next key. The Mac keyboard and macro firmware keep
  using the original combination. The user has confirmed that Lenovo screenshots reach
  the clipboard and Steam no longer opens after the modifier order fix.

The helper processes synthetic keyboards with extraInfo=0 while the Deskflow client is running,
matching Deskflow 1.27's injection format. The physical Lenovo keyboard keeps the standard
Ctrl+Tab. The helper's output is given its own marker to prevent reprocessing.
No typed text is logged; `deskflow-switcher-state.json` only contains status,
forward/backward/screenshot counts, and errors. App switcher and Command+backtick behavior on the Mac
stays native.

When the Deskflow connection drops or is replaced after the Mac server restarts, the
Lenovo helper releases the synthetic Alt and clears the key combination state from the old session.

If Command+Tab or the screenshot macro stops responding on Lenovo, run from the Mac Terminal:

```sh
gamedesk restart-shortcuts
```

This command uses the SSH alias `lenovo` and restarts the Deskflow helper on the Windows desktop.
The Windows account used by SSH needs to be signed in on the Lenovo desktop.

To reinstall, copy `windows/deskflow-switcher.cs` and
`windows/install-deskflow-switcher.ps1` along with `windows/clipboard-image-repair.cs`
to the Windows GameDesk folder, then run
that installer in PowerShell. Remove the exception with
`& "$env:LOCALAPPDATA\GameDesk\install-deskflow-switcher.ps1" -Uninstall`.
The base modifier mapping in the Deskflow configuration remains available after the helper is stopped.

The same helper normalizes Mac screenshots received by Deskflow on Windows.
In the November 1 check, a 3388×1538 image arrived complete as CF_DIB
with a V5/BI_BITFIELDS header, but Windows advertised CF_DIBV5 without data;
`Clipboard.ContainsImage()` returned true while `GetImage()` returned null.
The fix publishes a BI_RGB bitmap with a 40-byte header, an HBITMAP, and a standard PNG so
browsers such as WhatsApp Web can use the PNG. Image dimensions and pixel colors
are preserved; the image is not downscaled and the payload is not written to logs/disk.

`clipboard-image-repair.cs` only processes images still owned by the
Deskflow process and marked with `Deskflow Ownership`. Conversion runs in a worker
separate from the keyboard hook, checks the clipboard sequence before writing, and
keeps the marker to avoid a back-synchronization loop. The marker
`GameDesk Normalized Image 1` prevents repeated normalization, including after the helper
restarts; text is not rewritten. The result status is in the
`clipboard` object in `deskflow-switcher-state.json`. Its conversion unit tests are in
`tests/test_clipboard_image_repair.cs`; shortcut regression is still tested separately.
Native readback confirmed the clipboard PNG can be decoded at 3388×1538
(185761-byte PNG), with one repair and no errors/loop. Reading the bitmap
via `Windows.Forms.Clipboard.GetImage()` in the probe remained null; the PNG is
the representation available to browser apps in this fix. Confirmation of the
WhatsApp Web preview remains the final check in the user's app.

Since the October 28, 2026 fix, Deskflow uses a direct Tailscale path:
the server only binds to `100.118.145.10:24800`, and the Lenovo client uses
`remoteHost=100.118.145.10`. `clipboardSize=32` and `enableClipboard=true` are kept.
Transferring large clipboard images causes the Deskflow TLS path to stop responding,
followed by `server is dead` on the client and a stuck cursor. The problem still occurred when the
keyboard helper was stopped and when TLS used the Tailscale path. The user confirmed the
cursor was normal after Deskflow's internal TLS was bypassed through the Tailscale tunnel.

`[security] tlsEnabled=false` on both ends applies together with the server bind to the
Tailscale IP only; transport encryption is handled by WireGuard/Tailscale. Do not move
this listener to `0.0.0.0`/LAN without restoring TLS or another encrypted transport.
When testing the direct Tailscale connection, use the LAN endpoints of both computers.
The Command+Tab helper has been re-enabled after the transfer issue was resolved.
Backups before the migration are in `Deskflow.conf.before-cursor-repair-20261028` (Mac)
and `Deskflow.conf.before-transport-fix-20261028` (Lenovo).

If the Tailscale GUI app is removed and the Mac uses the CLI daemon, the address used
is `100.97.34.128`; `100.118.145.10` above belongs to the old GUI node. Deskflow and
GameDesk must be migrated on both computers. Run from the local Mac Terminal
as `shariski` without sudo, with the `falah` account's Windows desktop signed in:

```sh
/opt/homebrew/bin/python3 /Users/shariski/Work/gamedesk/tools/repair-cli-tailnet.py
```

The script checks Lenovo SSH via Tailscale IP `100.104.91.107` before changing the
configuration. Backups are saved in `~/.config/gamedesk/tailnet-backup-*` on the Mac and
`%LOCALAPPDATA%\GameDesk\tailnet-backup-*` on Lenovo. The script updates the Deskflow bind,
the GameDesk endpoint, and `HostName` in the Lenovo SSH block; then it restarts
the apps in their respective desktop sessions. The final result checks SSH, the
established Deskflow TCP connection, and the GameDesk agent heartbeat. Switching
physical monitor input still needs to be tried using the usual shortcuts.

Deskflow 1.27 also has a bug where the Mac cursor stays visible/moves while input
is actually on the client ([issue #10225](https://github.com/deskflow/deskflow/issues/10225)).
The local workaround `macos/cursor-guard.swift` provides a transparent panel with
an empty cursor while events leave the Mac, then removes it when they return.
This visual approach follows the [still-draft upstream fix](https://github.com/deskflow/deskflow/pull/10231).
The helper does not change mouse position, redirect input, or access the clipboard.

The initial panel-only version was not reliable: `NSCursor.set()` can only change the
helper app's cursor when another Mac app is active. Version 2 enables the
WindowServer property `SetsCursorInBackground` for the helper connection only (a private SPI, loaded
dynamically), with a readback before considering it available. The empty cursor image has an
explicit transparent RGBA bitmap. The helper checks the alpha of the `NSCursor.currentSystem` image,
so an active panel alone is not considered proof that the system cursor is empty.
Native testing on October 30 verified the property was active, the system cursor image
was transparent on two displays, and then the property/panel were released when returning to the Mac.
The visual usage result still needs user confirmation.

An A/B probe in the same session reproduced the initial version's failure: the app cursor
was transparent (`true`), but the system cursor was not transparent (`false`) when
background control was disabled. Enabling that property changed the system cursor
to transparent (`true`) without making the helper app foreground. The probe
restored the previous cursor image and disabled the property when finished.

`cursor-guard-state.json` contains `version`, `background_cursor`,
`system_cursor_blank`, and the reassertion count. Transition history and cursor
changes are stored in `cursor-guard-events.jsonl` (512 KB rotation, one backup), with no
keystroke or screenshot recording. Workspace/foreground changes trigger a recheck.
The installer waits for the old launchd job to fully detach before bootstrapping
again to avoid the error 5 race during upgrades.

Install or remove with:

```sh
python3 macos/install-cursor-guard.py
python3 macos/install-cursor-guard.py --uninstall
```

The installer installs the LaunchAgent `local.gamedesk.cursor-guard`, plus the
`[core] enableEnterCommand/enterCommand` and `enableExitCommand/exitCommand` hooks on
Deskflow. Binary and state are in `~/.config/gamedesk/cursor-guard*`.
The panel is automatically released if the Deskflow process that owns the event exits. Event ordering
uses the sending process's start time so late events do not cover a Mac that
has already been re-entered. The modifier settings, 32 MB clipboard, and Tailscale bind
are kept. The backup before installation is
`~/Library/Deskflow/Deskflow.conf.before-cursor-guard-20261030`.

In the original Xiaomi setup, the Mac uses HDMI 2 and Lenovo uses USB-C. Video,
audio, and the controller do not pass through the broker. The Windows agent checks for requests
every second. Windows must be signed in, Lenovo must be on, and both computers
must be able to reach each other via LAN or Tailscale.

## Arzopa without DDC (October 27, 2026)

In this setup, the Arzopa is identified as GWD2160, 2560×1600. DDC reads for
brightness, input `0x60`, VCP version, and capabilities failed from Windows;
reads from the Mac also failed. The user has confirmed physical switching **Mac → Windows
and Windows → Mac** through the GameDesk signal flow. The Xiaomi is currently connected
only to the Mac so it does not need to be moved; only the Arzopa switches computers.

Enable the signal path in the Mac configuration, then update the Windows agent as usual:

```sh
gamedesk configure --signal-display-uuid 95CB11B9-EF93-4BF9-921C-4EB6C16A64E2
gamedesk service restart
gamedesk windows-setup --copy
```

The installed setup already uses agent version 10 and the current Mac endpoint
`http://100.118.145.10:48732` (LAN `192.168.1.16`). The configuration on both computers
has been updated directly. The agent still starts through the same Startup shortcut.
Do not copy the historical IPs in the migration section below without checking `gamedesk status`.

`gamedesk lenovo` wakes the Windows display and waits for the agent response before
disabling the Arzopa on the Mac. `gamedesk mac` enables the Arzopa on the Mac before
the agent asks the Windows display to enter standby. This does not put the Windows computer to sleep.
The Xiaomi still uses DDC if its identifier is detected on Lenovo; if not,
the command is skipped. Use the model identifier `XMI27A1` to detect this Xiaomi.

Agent 9 fixes the condition where `SC_MONITORPOWER=-1` is accepted but the Windows
display stays OFF, so the monitor goes to No Signal after the Mac is disconnected. Wake now
resets the display timer via `SetThreadExecutionState`, with opposite mouse movement
without clicks as a fallback. The agent reads `GUID_SESSION_DISPLAY_STATUS` and only
acknowledges the request after Windows reports ON. Standby is also awaited until OFF.
If wake fails, the broker restores the Mac signal. This power status is Windows OS status,
not a read of the Arzopa physical input source.

The November 2 fix handles failure to return to the Mac after the service has run
for days. The old broker still saw the Arzopa as inactive and repeatedly got
error 1001, while a new CoreGraphics process saw the same display was already active.
`display_signal.py` now performs the native query and change in a short separate process
on the main thread, then checks the result through another new process.
Error 1001 is only considered resolved when a fresh readback proves the target condition
has been reached; failures that do not change the status are still reported. The broker service
does not load the CoreGraphics framework into a long-lived process. Agent 10 also
re-registers the power callback before each command to refresh the initial status
after long uptime/desktop switching. Fresh-process tests and the Lenovo
→ Mac cycle have passed; the final status is Mac active and Windows display OFF.

Windows standby applies to all displays in the user session. Windows keyboard/mouse
input can wake it again. Auto-switch and switching time still follow the monitor
firmware; the CLI response indicates the OS command has finished, not a read of the
Arzopa physical input. Verify both directions visually after changing cables/topology.
The Mac stores the identity of the disabled display so it can enable it again;
logout/reboot restores the default connection. The Xiaomi must remain the Mac's main screen.

Disable the Arzopa path with `gamedesk configure --signal-display-uuid ''`, restart
the service, then update the agent. The original Xiaomi DDC path remains available.

References: [Arzopa DDC can be affected by path/driver](https://github.com/rockowitz/ddcutil/issues/307),
[input-select is separate from brightness support](https://betterdisplay.pro/guide/faq/connections/missing-input-source/),
[disconnection API used by displayplacer](https://github.com/jakehilborn/displayplacer/blob/master/src/DisplayPlacer.c),
[Windows display execution state](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-setthreadexecutionstate),
[Windows session display notifications](https://learn.microsoft.com/en-us/windows/win32/power/power-setting-guids).

## Mac

Python 3 and m1ddc from Homebrew are already available in this setup. No pip dependencies.

```sh
chmod +x /Users/shariski/Work/gamedesk/gamedesk
mkdir -p ~/.local/bin
ln -s /Users/shariski/Work/gamedesk/gamedesk ~/.local/bin/gamedesk
gamedesk init --mac-input 18 --lenovo-input 16 --display-uuid 8B97506A-F70D-4C8B-A41E-BFCF7A02B898
gamedesk service install
gamedesk status
```

`init` detects the Mac's LAN IP. If needed: `gamedesk init --lan-ip 192.168.1.8`.
The service is a user LaunchAgent and starts automatically at Mac login. The LaunchAgent also
keeps running when the terminal is closed or an SSH session exists, as long as the Mac login session is still active.

The configuration and token are stored with `600` permissions in `~/.config/gamedesk/`.
Service logs are in `~/Library/Logs/gamedesk/`.

## Install the Lenovo agent once

On the Mac:

```sh
gamedesk windows-setup --copy
```

The install command is copied to the Mac clipboard; copy **the same command text** to Lenovo
(for example via a private chat or the clipboard app you already use).
The text is also saved in `~/.config/gamedesk/windows-setup.txt`.
Run it in **Windows PowerShell as a regular user**, not Administrator.
Windows does not need Python, an SSH server, Tailscale, or new inbound ports.

The installer downloads two small scripts along with the configuration from the Mac service over the LAN.
If the ControlMyMonitor path has not been filled in, the dialog asks you to select an existing exe.
The installer asks for:

1. The input number for the Mac that works in ControlMyMonitor. The current setup uses
   HDMI 2 (`18`); the old setup used USB-C (`16`).
2. Monitor identifier. Default is the Xiaomi serial `6638000001448`; use the unique identifier
   from **Ctrl+M** in ControlMyMonitor if different. `Primary` can change when the display
   configuration changes, so the serial number or device name is more suitable.

The agent is stored in `%LOCALAPPDATA%\GameDesk`. The `GameDesk.lnk` shortcut in the Startup folder
runs it without a window at login. Its only job is to run the Mac input commands
saved in the local configuration, not to run shell commands from the network.

Agent version `6` automatically opens a minimized ControlMyMonitor GUI instance
when it starts. Before each request, the agent checks for a process from the same exe
path in the current Windows user session. If the app is closed, the agent reopens it
and waits until it is ready before running the command line. An existing instance is used
without reopening it. The command line's working path is the same as the ControlMyMonitor folder.

To update the installed agent, run `gamedesk windows-setup --copy`
on the Mac and run the text in Lenovo PowerShell as before. Confirm input
`18` and identifier `XMI27A1`. `gamedesk status` will show
`agent_version: "6"` once the update is active.

If you want ControlMyMonitor to start in the tray without a main window, the app has
**Put Icon On Tray** and **Start As Hidden** options. Enable both through the Options menu
in the app. The agent does not write or change your ControlMyMonitor configuration.
See the [NirSoft version history](https://www.nirsoft.net/utils/control_my_monitor.html) for these options.

After the installer finishes, run `gamedesk status` on the Mac: the Lenovo agent should be `online`.
Test `gamedesk lenovo` then `gamedesk mac`, while making sure the monitor actually switches.
A completion response from m1ddc/ControlMyMonitor is **not** verification of the panel's physical input.
The agent checks the input via `/GetValue` before writing. Reads of `0` are retried
up to two times with a 500 ms delay as long as the request timeout still allows.
Use the unique model ID `XMI27A1` in this setup; device numbers `Monitor0/Monitor1` can change. If the identifier is not
readable or does not point to a known input (16/18/27), the request fails with
a message asking you to match the Windows identifier, rather than reporting success.

### Changing the configuration

Before setup or when you want to change settings:

```sh
gamedesk configure --windows-exe 'C:\Tools\ControlMyMonitor.exe' --mac-input 18 --lenovo-input 16
gamedesk configure --display-uuid 8B97506A-F70D-4C8B-A41E-BFCF7A02B898
gamedesk configure --windows-monitor '6638000001448'
gamedesk service restart
gamedesk windows-setup --copy
```

Repeat the Windows setup after changes so the agent uses the new configuration.
The installer stops the old agent instance and starts its replacement.
The values you choose during Windows installation are stored on Windows and visible via
`gamedesk status`. Those values do not automatically change the Mac configuration.

The switch to USB-C on October 19, 2026 did not connect the monitor directly to
NVIDIA: the native probe still places the Xiaomi XMI27A1 on Intel HD Graphics 630.
Windows briefly selected 3840×2160 at around 60 Hz, then read back 2560×1440 before
being restored to 1600×900 60 Hz. The new mode passed CDS_TEST and was saved to the registry;
the user confirmed practice FPS was back to 60. Capture remained disabled.
ControlMyMonitor input reads may return `0` when the Windows
USB-C connection is inactive after the panel is moved to the Mac HDMI. Therefore, do not
treat a read from an inactive connection as proof that the switch failed.

## Control from outside the home

SSH to the Mac through the Tailscale you already use:

```sh
ssh shariski@100.97.34.128 '~/.local/bin/gamedesk lenovo'
ssh shariski@100.97.34.128 '~/.local/bin/gamedesk mac'
ssh shariski@100.97.34.128 '~/.local/bin/gamedesk status'
```

Use the Mac username/address that actually works in your SSH configuration.
Absolute paths are needed if the SSH session PATH does not include `~/.local/bin`.
No GameDesk web app or service needs to be exposed to the internet.

## Moving from LAN to Tailscale

Tailscale support is already configured on the Mac service at `100.97.34.128:48732`.
The agent can still use the LAN until you complete the following migration.
The node's Tailscale address stays the same as long as the node is registered; LAN DHCP changes do not
change this address. This installation uses the Tailscale connection for the agent,
while games use the normal internet route when Exit Node = None.

### 1. Install Tailscale on Lenovo

1. Download the `.exe` installer from [official Windows downloads](https://tailscale.com/download/windows).
2. Run the installer and accept Windows' installation prompts.
3. Click the tray arrow near the Windows clock, right-click the Tailscale icon, and choose **Log in**.
4. Log in to the same account/tailnet as the Mac. Make sure **Mac mini** appears in the
   **Network devices** list or on [Machines](https://login.tailscale.com/admin/machines).
5. In the Tailscale menu, choose **Use exit node → None**. If the exit node submenu does not
   appear because no exit node is available, leave the default configuration.
6. Under **Preferences**, enable **Run unattended** and accept the app dialog.
   This keeps the Windows Tailscale connection up after restart/logout. The GameDesk agent
   itself still runs when the Windows user logs in, because it needs the display session.

References: [Windows installation](https://tailscale.com/docs/install/windows),
[Run unattended](https://tailscale.com/docs/how-to/run-unattended),
[exit node settings](https://tailscale.com/docs/features/exit-nodes/how-to/setup?tab=windows).

### 2. Test the connection from Lenovo

In regular Windows PowerShell:

```powershell
& 'C:\Program Files\Tailscale\tailscale.exe' status
& 'C:\Program Files\Tailscale\tailscale.exe' ping 100.97.34.128
Test-NetConnection 100.97.34.128 -Port 48732
```

`status` must show the Mac mini in the tailnet. `ping` must get a reply
and the port check must show **TcpTestSucceeded: True**. Ping through a relay
can still work for monitor control; it does not redirect the game's internet route.

### 3. Change the agent installation endpoint from the Mac

```sh
gamedesk configure --network tailscale --tailscale-ip 100.97.34.128
gamedesk service restart
gamedesk windows-setup --copy
```

The setup command now uses Tailscale. Move the copied text to
Lenovo PowerShell and run it as a regular user. The installer updates the existing agent,
config, and startup. At the prompt use **16** and
**`XMI27A1`**; these are the values that already work in the current setup.

After migration, `%LOCALAPPDATA%\GameDesk\config.json` on Lenovo must contain:

```json
"server": "http://100.97.34.128:48732"
```

This HTTP sits inside the Tailscale tunnel, which encrypts connections between devices.
The old LAN endpoint remains available during the transition. Agent success on the LAN does not yet
prove the migration, so check the agent endpoint in the next step.

### 4. Test control and restart

On the Mac:

```sh
gamedesk status
```

The service and agent must be **online**. In the agent information, `server` must be
`http://100.97.34.128:48732` and `source_ip` must be the Lenovo Tailscale IP (100.x).
The setup endpoint line alone is not proof that the agent has been updated.

Then run each one in turn and watch the panel:

```sh
gamedesk lenovo
gamedesk mac
```

The first command must show Lenovo; the second must return to the Mac. To test
restart, save your work, restart Lenovo and log in, then repeat `gamedesk status`
and both commands. Repeat after restarting and logging in to the Mac. Allow a few seconds for
the connection and agent startup; the Mac's external listener retries every 15 seconds if
the network interface is not ready at login.

### If a step fails

| Symptom | Next step |
| --- | --- |
| Mac not shown in `tailscale status` | Match the account/tailnet and make sure both devices are connected; check Machines if a device is awaiting approval. |
| Tailscale ping works but TCP port fails | On the Mac run `gamedesk service restart`; make sure Mac Tailscale is active and the firewall allows the Python service. |
| Port works but agent is still LAN/offline | Repeat the new setup from `windows-setup --copy`; check the `server` field in the Windows config. |
| Agent online but monitor does not switch | Send the output of `gamedesk mac` and `gamedesk status`; check the number 16 and the device name in use. |
| Agent not online after restart | Log in as the Windows user that installed the agent; make sure the GameDesk shortcut in `shell:startup` and Tailscale are connected. |

If you need to return to the LAN:

```sh
gamedesk configure --network lan --lan-ip IP_LAN_MAC_SAAT_INI
gamedesk service restart
gamedesk windows-setup --copy
```

Rerun that setup on Windows so the agent endpoint also returns to the LAN.

## Connections and timeouts

The broker listens on `127.0.0.1:48732` for the CLI and on the Mac's LAN IP on the same port for
the Windows agent. If configured, the Mac's Tailscale IP is also listened on on the same port.
Switch commands are only accepted from loopback with the CLI token.
The agent uses a separate token to fetch and acknowledge requests. The
agent network uses HTTP on the private LAN; remote CLI access uses SSH/Tailscale.

Requests wait at most 18 seconds. Commands that have not been picked up and have expired
are not sent after Lenovo comes back online. Requests that have already been picked up are not
resent if the response is lost. If a timeout occurs after pickup, the CLI states
that the physical result is not yet known. Restarting the service also clears pending requests.

If the Mac's IP changes after moving from Wi-Fi to LAN, update:

```sh
gamedesk configure --lan-ip IP_LAN_MAC_BARU
gamedesk service restart
gamedesk windows-setup --copy
```

An IP reservation in the router can keep the address the same.
In Tailscale mode, LAN IP changes do not require updating the agent. The loopback and
Tailscale listeners do not depend on the old LAN IP being available; network
listeners that are not ready are retried every 15 seconds.

If the agent is offline, check whether both devices are on the same network, the Mac service is running,
and the Mac address is correct. If the macOS firewall blocks the connection, allow the Python running
the service on the home network. Do not turn the firewall off entirely.
On Lenovo, check `%LOCALAPPDATA%\GameDesk\agent.log` or run the agent visibly:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\GameDesk\agent.ps1"
```

The agent must only run once. For debugging, stop the background instance from
Task Manager before running it visibly.

## Stopping / removing

Mac:

```sh
gamedesk service stop
rm ~/Library/LaunchAgents/local.gamedesk.plist
rm ~/.local/bin/gamedesk
```

Windows:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\GameDesk\uninstall.ps1"
```

After the agent has stopped and the startup shortcut has been removed, the `%LOCALAPPDATA%\GameDesk` folder
can be deleted. ControlMyMonitor remains.

## Development verification

```sh
python3 -m unittest discover -s tests -v
pwsh -NoProfile -File tests/test_agent_startup.ps1
```

The tests use a simulated agent and a mocked m1ddc: authentication, token separation,
delivery and acknowledgment, timeout/expiry, and rejection of concurrent commands.
These tests do not prove Windows hardware or monitor capability.
The PowerShell test checks script parsing and the flow for opening a GUI that is not running,
using the existing instance, reopening it after it is closed, and propagating startup errors.
Windows process discovery/launch is mocked in that test; final testing must be done
with ControlMyMonitor on Lenovo after the agent is updated.

Command line references: [ControlMyMonitor / NirSoft](https://www.nirsoft.net/utils/control_my_monitor.html),
[m1ddc](https://github.com/waydabber/m1ddc).

## Fantech USB controller on Bridgeplay

The November 14, 2026 fix for the Fantech Shooter II USB (`0f00:0570`):
the old mapping placed Start at `b7`, even though that is the digital R2 button on the
USB descriptor with 14 buttons. The correct USB mapping uses Select `b8`,
Start `b9`, L3 `b10`, R3 `b11`, plus analog triggers L2 `a3` and R2 `a4`.
The dongle mapping `0f0d:0162` has a different order and is kept as-is.

To reinstall after the Bridgeplay database changes:

```sh
python3 macos/fix-fantech-usb.py
```

The script backs up `~/Library/Application Support/bridgeplay/gamecontrollerdb.txt`
before replacing it atomically. Running it again with no changes creates no
additional backup. Keep Steam Input disabled and the launch options
`BRIDGEPLAY_RAW_CONTROLLERS=1 %command%`. After a match ends, close
eFootball completely and reopen it so Wine loads the new mapping.

Verification uses SDL2 from the same Wine runner, with a virtual controller
that sends all 14 raw buttons, 6 axes (including trigger digital buttons),
and 16 D-pad combinations:

```sh
xcrun clang -arch x86_64 -Wall -Wextra tests/test_fantech_usb.c -o /tmp/test-fantech-usb
/tmp/test-fantech-usb \
  "$HOME/Library/Application Support/bridgeplay/runners/crossover-winecx-11.17/CrossOver/lib/libSDL2-2.0.0.dylib" \
  "$HOME/Library/Application Support/bridgeplay/gamecontrollerdb.txt"
```

The old mapping produced 10 failures, including R2 triggering Start; the new mapping
passes. Reading the physical USB controller also showed R2 changing the trigger axis
without activating Start on the new mapping. In-game verification still requires a
game restart, because the already-running Wine process retains the old mapping.

## Local manual recording on macOS

The current local profile uses **1280×720, target 60 FPS, H.264 and game audio**.
`gamedesk record start` and `gamedesk record stop` are available as manual controls.
`match_auto`, `auto_record`, and `calibration_armed` are disabled. Direct recording
uses `GameDesk Capture.app`, an ARM64 Swift binary compiled with `-O`,
ScreenCaptureKit, and `SCRecordingOutput`; it does not go through Sunshine/Moonlight or the
Python video encoder. Python handles process control and the file queue.

The `local.gamedesk.recording` worker is persistently disabled via
`launchctl disable gui/$(id -u)/local.gamedesk.recording`, so it does not come back
at login. Manual recording still works. Upload happens
automatically after the recorder closes and validates the file:

```sh
gamedesk record start
gamedesk record stop
gamedesk record upload  # Optional: retry the queue manually
```

`auto_upload=true` enables a dedicated uploader for newly finished recording IDs.
The uploader only lives during the upload, limited retries, and YouTube verification, then
exits; there is no service checking the game or queue when there is no work.
Start/stop can also be triggered by UDP activity in eFootball Net (see below).
Test recordings, held pilots, and profiles with
`auto_upload=false` do not start the uploader. Files are still saved if login is required
or the upload fails. Two uploaders are serialized through a lock so they do not upload
concurrently. The uploader checks YouTube processing with backoff: every 15 seconds for
the first 5 minutes, every 60 seconds for the next 25 minutes, then every 5 minutes up
to 2 hours, and every 15 minutes after that until verification succeeds or stops after
three failures. Any newly finished recording also resumes verification for jobs left in
`processing`. `gamedesk record upload` tries the ready queue from
newest recording to oldest.

Manual and legacy uploads check the file with `ffprobe` and require a readable
video track with a minimum duration of 10 seconds. Automatic match recordings
from eFootball Net require at least 120 seconds, so short aborted matchmaking
clips are not merged or uploaded. GameDesk marks recordings that fail validation
as `skipped_invalid` in `gamedesk record status` and deletes the local file when
`delete_after_upload` is enabled.

`upload_raw=true` uses the captured MP4 without additional normalization/transcoding.
While recording, stop checks, parent process, game window, and storage checks still
run to close the file safely. This differs from automatic match detection.
When not recording, the capture process and recording companion are not running; the uploader
may still live until the upload/verification of the newly finished recording ends.
The monitor switching broker is a separate service.

### Automatic video from eFootball Net

Enable **Automatically record match video** in eFootball Net's **Live monitor**
or **Monitor** menu, or run `efootball-net recording --enable` once. Keep the app
open with **packet details** enabled while playing on the Mac. The existing
local recorder starts when sustained match UDP is detected and stops after more
than 15 seconds of quiet traffic, an endpoint change, game exit, disabling the
setting, or monitor shutdown. Initial detection takes at least five seconds;
these are connection boundaries rather than exact kickoff/full-time detection.

This bridge uses the current capture and automatic-upload configuration, without
requiring the old recording LaunchAgent or UI watcher. It never takes ownership
of an existing manual capture, and manual stop suppresses restart for the same
detected match. The setting persists and applies only to desktop gameplay.
Use `efootball-net recording --disable` to return to manual control.
If an established capture stream fails during the same match, the bridge can
record a continuation file after a three-second delay, with at most three recovery
attempts. Manual stop, storage limits and permission errors do not restart capture.
Capture failures retain their native error code and stop reason even when the
partial video is valid and queued for upload. ScreenCaptureKit error `-3822`
means macOS stopped recording because of insufficient storage; it does not mean
the UDP match ended. Footage after a stopped capture cannot be recovered.
See [eFootball Net instructions](efootball_net/README.md#automatic-match-video).

### Controller clip markers

A spare GameSir Tarantula 8K button can mark a moment without touching the
keyboard. In Deadband, remap **T1** to the keyboard combination
`Ctrl+Shift+F12` (the setting is stored on the controller). Quit Deadband while
playing; it holds the controller HID interface exclusively, so eFootball Net
cannot read the button until Deadband exits. The first time, allow **eFootball
Net** in **System Settings → Privacy & Security → Input Monitoring** if
macOS asks (the badge says `allow Input Monitoring for eFootball Net` until
granted). eFootball Net reads the controller's HID keyboard report directly (no
global keyboard hook) and adds a
`Clip` marker to the active eFootball Net session, with a small status line in
the Controller tab. While a session is active a small non-activating badge shows
`● Clip ready` (or `● Clip off — close Deadband`) at the top-right; a successful
press plays a short sound and flashes `✓ Clip marked`. A 3-second cooldown
ignores accidental double presses with a different sound and `Already marked`
flash; pressing with no active session shows `No active session` and sends
nothing.

After the local match recording finishes, GameDesk cuts one MP4 per `Clip`
marker from the full recording into `<recordings_directory>/Clips/`. The
default window is **60 seconds before** and **10 seconds after** the marker,
clamped to the recording; override it with `clip_before_seconds` and
`clip_after_seconds` in `~/.config/gamedesk/recording.json`. Clips are
local-only: they are never uploaded, never enter the upload queue or merge, and
recording cleanup/merge deletion never touches `Clips/`. Clip cutting is
best-effort after capture has finished and its failure never blocks or fails
the recording, upload, or merge. Recovery of an interrupted recording uses the
same idempotent export before the recovered job is queued, and recordings
without a `net_session` have no markers to export.

### Session batching and per-match chapters

YouTube limits how many videos a channel can publish per day. When
`"merge_enabled": true` is set in `~/.config/gamedesk/recording.json`, finished
matches stop uploading on their own and wait in the `pending_merge` phase. All
matches from one eFootball Net session are merged into a single Unlisted video
with a chapter per match.

A session closes when monitoring stops, after 60 minutes without a new match, or
when you press **Close session & upload** in the Live monitor. A session with a
single match is uploaded directly instead of being merged. Because the recording
LaunchAgent is intentionally disabled, every finished match in a merge-enabled
profile starts a small watcher process for its session (one per session, guarded
by a lock). The watcher checks every 30 seconds until the session ends or goes
idle, then starts the merge and exits; it also starts the single upload for a
one-match session, and falls back to per-match uploads after a failed merge. Use
`gamedesk record merge --session <id>`, `--day YYYY-MM-DD`, or `--all-pending`
from the terminal for the same operation.

Check the queue from a terminal with `gamedesk record merge-status`. Add
`--watch` to refresh every 10 seconds and `--json` for scripting. It shows what
is merging or uploading (with upload progress), what is still waiting to be
packed, whether the next pack is blocked, and the URLs of finished videos.

Recordings made before this feature have no `net_session`. Instead of one video
per calendar day, `--all-pending` and the automatic scheduler pack those legacy
files into blocks of up to `merge_max_hours` (four hours by default) without
respecting day boundaries. Short days therefore share one video and get a proper
chapter list, and the 77-file backlog becomes a handful of uploads instead of
one per day. A block never spans two sessions, and automatic match recordings
shorter than two minutes (or legacy recordings shorter than ten seconds) are not
merged; they are left to the normal uploader, which marks them `skipped_invalid`.

Enter the result while it is still fresh with
`gamedesk record note <recording-id|--last> "vs Budi 2-1"`, or through the
**Result** field in the Live monitor. Notes are accepted up to 15 minutes after
the last match; a note is refused once its recording has been merged.

Parts are sized from the free space on the recording volume (at most 11 hours and
200 GB per part, with a 2.2x encode reserve), and the default soft cap is four
hours per part (`merge_max_hours`). Merging is serial: build, upload, verify, and
only then delete the originals and the per-match raw captures. A group that fails
three times degrades to ordinary per-match uploads instead of retrying forever.
YouTube needs at least three timestamps for a chapter list; two-match videos list
their matches as plain description lines.

### External recording storage

This Mac stores game videos in `/Volumes/External/GameDesk`. Both capture files
and any optional video export are written to the selected recording folder;
the existing upload queue points to those files. Small configuration files,
session manifests and logs remain on the Mac.

The configuration in `~/.config/gamedesk/recording.json` binds
`recordings_directory` to `recordings_volume.mount_point` and the drive's
`recordings_volume.uuid`. Before capture, export, upload or verified deletion,
the recorder checks that the expected volume is mounted. A missing drive, or a
different volume using the same name, produces an error instead of creating a
replacement folder on the internal disk. Local capture also checks for storage
disconnection while recording and stops with `storage_unavailable`.

Keep the external drive connected throughout recording and upload. Existing
videos were copied with size and SHA-256 verification, upload/session paths were
updated, and internal originals were removed only after verification. Migration
receipts and metadata backups are kept under
`~/.config/gamedesk/storage-migration-*/`.

Starting November 22, the local profile uses `capture_queue_depth=5` and
`capture_pacing=display`. On displays whose refresh rate is known not to
exceed the recording target, capture follows the display cadence without a second
`1/fps` throttle. Faster displays, combinations that exceed the target, or an unknown
refresh rate use the usual FPS cap. The resolution/target remains 720p60.
A five-frame buffer adds two surfaces of capacity compared with three frames, about
7 MiB for a 1280×720 BGRA image, outside other codec/WindowServer allocations.

Per-frame statistics are only computed when the helper is run with
`--diagnostics`. The normal capture format remains BGRA;
the YUV format `420v` is not yet suitable for this path. The window existence check
requests information only for the recorded window ID. `capture_fps`
is now passed to the recorder; the installed profile remains 60.

The November 22 synthetic test compared the old mode, five-frame buffer only, and display
cadence on the same binary. Buffer alone did not improve cadence. Display
mode reached 60 FPS on short samples and about 58.95 FPS on a 20-second sample,
compared with 55–56 FPS before. Helper CPU stayed around 3% of one
core and RSS around 37 MiB. One stall of about 335 ms still appeared in longer
tests, so this does not yet guarantee there is no stutter in real gameplay.
System memory/GPU has not been isolated from desktop activity. 74 Python tests and
native tests for the refresh-rate boundary passed. [Measurement results](analysis/capture-cadence-improvement-20261122.json).

Buffer parameters 3–8 and pacing `capped`/`display` are passed to the helper without
rebuilding. Session state stores the effective pacing, source refresh rate, and
capture interval to distinguish a fallback from the requested setting.

November 18 validation: 47 regression tests passed. Two 12-second synthetic captures
produced 1280×720 H.264 MP4s with an audio track. The new settings produced
675 frames/12.13 seconds; the old settings on the same binary produced 667 frames/12 seconds.
The test source was about 56 FPS, so this does not prove constant
60 FPS output/gameplay. Native helper CPU was about 2.92% vs 3.01% of one core, peak RSS
36.58 vs 36.55 MiB. The difference does not yet prove total CPU/RAM savings;
the Python control worker, GPU, and shared video allocations are not fully covered.
Details and measurement limits: [JSON report](analysis/recording-performance-20261118.json).

The RSS above differs from the Memory column in Activity Monitor. Follow-up
`top MEM` measurements found WindowServer stayed around 1 GB when all capture was off:
1018 MiB before the test window opened, 1050 MiB with only the test window,
1032–1044 MiB during capture, and 1052 MiB after all test processes closed.
WindowServer's numbers change with the whole desktop; these results do not isolate
allocations specific to the recorder or prove no cache is retained. Do not
add the helper RSS to all of WindowServer memory as recording cost.
Full snapshot: [system memory](analysis/recording-memory-footprint-20261118.json).

These changes reduce unnecessary work, but capture,
color conversion, encoding, and file writing still use resources. There is still no
lag-free guarantee or proof that the optimization limit has been reached. Synthetic
window testing does not replace comparing eFootball frame times with
recording off and on under the same match conditions.

Rebuilding the ad-hoc signed binary changes its signature. If macOS
still rejects capture after toggling permission back on, reset only this
app's permissions, trigger the permission request, then approve it again in Settings:

```sh
tccutil reset ScreenCapture local.gamedesk.capture
python3 capture_app.py capture --request-permission
```

If the status remains `Denied`, remove the old entry with the − button and re-add
`~/Applications/GameDesk Capture.app` via + in the Screen & System Audio
Recording section, then enable it. Re-adding is what restored access in
that validation; toggling alone was not enough.

## History of eFootball recording to Mac and YouTube

**Status: capture and stream are suspended; both online pilots failed performance.**
The user reported severe lag around 40 FPS, then back to 60 FPS after all
capture and streaming were stopped. `match_auto`, `pilot_one_match`, `auto_record`, and
`calibration_armed` are off; the guard refuses normal starts. Profiles that were accepted
in short trials are not suitable for automatic activation for online matches.

The next test lowered the **screen and game client** to 1280×720@60 Hz,
while the stream stayed at 720p60. A 90-second test was considered comfortable; after the next
single-match test lasting 15 minutes 55 seconds, the user said it was still too laggy.
Gameplay HUD samples ranged from 37–54 FPS. The intro trigger was missed in the 720p test,
so the recorder was started manually from team setup; Full Time was successfully
recognized and recording stopped automatically. Regular triggers remain off, and the guard
refuses enable so the failing stream does not start again. **The screen and game client
have been restored to 1600×900@60 Hz** after the test. Changes during the test were
temporary without Windows registry updates. The `windows/display-trial.cs` helper only changes the identified Xiaomi monitor,
tests mode support, and logs the game client size
before/after. Results are in `display-720p-trial.json` and
`display-720p-capture-trial.json` in the GameDesk configuration folder.

### Everyday flow

1. Use the GameDesk Lenovo shortcut, Deskflow, and controller as usual.
2. When eFootball is ready, the Mac prepares the Sunshine → Moonlight stream over Ethernet.
   The UI watcher on the Mac checks 320×180 grayscale frames twice per second without
   saving idle screenshots or video.
3. The screen with both clubs, Collective Strength, and rank/rating starts recording.
   The Matchmaking Successful/Proceed popup does not start recording. Team setup,
   formation, gameplay, halftime, pause, and replay are included in the same recording.
4. Full Time ends the recording after an additional six seconds. Returning to the menu
   for at least one second also ends it; the 45-minute backup limit applies.
   There are a few seconds of capture startup after the intro is recognized.
5. The Mac prepares the video and uploads it to **@sirfalski** as **Unlisted**.
   The original recording and export result are deleted only after the channel, privacy, and
   YouTube processing have been successfully verified. A failed upload still keeps the file.

No Vial binding or new Windows shortcut is needed. The Lenovo laptop can stay
closed with an external monitor. The stream keeps running while the game is open so
the brief intro is not missed; idle produces no video file, but the encoder,
Ethernet, and decoder still work. Close the game or disable the trigger to
stop the stream. The Mac must be on and logged in.

### Last trial profile (inactive)

| Part | Setting |
| --- | --- |
| Lenovo screen/game | 1600×900, 60 Hz; game settings are not changed by capture |
| Lenovo capture | Sunshine portable v2025.122.141614, Desktop Duplication, Intel Quick Sync veryfast |
| Sunshine priority | CPU Normal and GPU Normal, GameDesk processes only |
| Ethernet stream | H.264 1280×720, target 60 FPS, 12 Mbps |
| Mac client | Moonlight 6.2.0, hardware decode, windowed, remote input disabled |
| Mac recording | ScreenCaptureKit, Moonlight window only along with audio, no microphone |
| YouTube export | 1920×1080 60 FPS, Lanczos, VideoToolbox H.264 High 12 Mbps, original AAC |

### Future direction: external capture to the Mac

The recommendation after both pilots failed is HDMI input through a capture card
whose USB connects to the Mac. Lenovo outputs the screen signal to HDMI IN;
HDMI OUT/passthrough passes it through to the monitor. Capture, recording encoding,
UI observation, and upload then run on the Mac without Sunshine/OBS capture
on Lenovo. This is still a proposal; no video capture device has been detected on the Mac yet.

Choose based on **60 FPS capture** and macOS/Apple Silicon support, HDMI
passthrough, and acceptance of the 1600×900@60 input used by the game. Do not
assume all 1080p60 cards accept 900p: the official
[Elgato Neo](https://help.elgato.com/hc/en-us/articles/26438781217933-Elgato-Game-Capture-Neo-Supported-passthrough-and-capture-resolution)
table does not list 900p. The
[HDMI/USB connection](https://www.elgato.com/us/en/s/user-manual/game-capture-neo) manual
shows a passthrough-to-monitor and USB-to-Mac diagram, not confirmation
of Neo compatibility with the 900p mode of this setup. No model has been chosen yet.

The current cables are Lenovo USB-C → DisplayPort and Mac HDMI2. With HDMI capture,
the Lenovo path needs to use HDMI (directly or with a USB-C → HDMI adapter) then
passthrough to the monitor's HDMI1; the GameDesk Lenovo shortcut needs to be adjusted from
DP input (16) to HDMI1 (17). Do not change the shortcut before moving the cable.
The Mac stays on HDMI2 (18). Integrating the capture card source, intro trigger, and real testing
still has to be done once the device is available; this is not an active system.

An example quality the user accepted: <https://youtu.be/ocpMxMMdLBM>.
The upload file and intermediates were deleted after YouTube verification.
Source detail remains 720p; upscaling is not true 1080p detail. 60 FPS normalization
repeats frames if needed and does not restore missing source frames.
In the short trial the stream was received at about 58.59 FPS and was considered comfortable.
That result did not hold up in the full online test; this profile is declared failed
based on user experience, not just stream FPS numbers.

Sunshine does not install audio/virtual gamepad drivers, change resolution automatically,
or handle keyboard/mouse/controller; Deskflow still handles input.
Sunshine captures the Lenovo screen: other applications shown in front of it
while recording is running can also end up in the video.

### Controls and recovery

```sh
gamedesk record match status          # Detection status and last match
gamedesk record match enable --pilot  # Test one match then disable automatically
gamedesk record match enable          # Enable the regular trigger
gamedesk record match disable         # Stop the watcher and stream
gamedesk record status                # Recordings and upload queue
gamedesk record open                  # Latest verified video on the Mac
gamedesk record stop                  # Stop the current match, queue the upload
gamedesk record start                 # Record manually while the game is running
gamedesk record start --test --seconds 10  # Local test, not uploaded
gamedesk record sunshine status       # Viewer and profile status
gamedesk record sunshine stop         # Stop the stream when the trigger is off
```

After a manual stop, recovery does not restart the same match. The next match
intro can still start recording. `record open` excludes internal test uploads from the latest
result; this command opens the browser on the Mac.

The `local.gamedesk.recording` LaunchAgent runs after Mac login and restarts
if its process stops. Windows agent version **7** sends game presence,
PID, and foreground status through the existing broker. UI observation no longer
runs repeated screenshot/PowerShell on Lenovo.

The Windows task `GameDesk-Sunshine` runs on demand, with no login trigger
or Sunshine service. The host stops when the game closes or the Mac heartbeat is lost
for more than 90 seconds. A disconnected viewer is re-provisioned. The Sunshine-specific
firewall rules only allow the Mac LAN IP and are cleaned up when the host stops normally.
The stream network uses the LAN; SSH manages the lifecycle, and the GameDesk monitor still
uses the existing Tailscale endpoint. Adjust `lan_ip` and host settings
if the DHCP address changes.

When the recording worker stops abruptly, the native app tries to finalize the MP4 and
the service checks the result. Valid recordings are passed to the queue; a match still
in progress can continue in a separate file marked `(lanjutan)`. A sudden power loss
can leave an unfinished, unreadable MP4; that file is
held for inspection, with no automatic deletion or upload. Resumable uploads
and interrupted exports are retried after the service returns.

The **GameDesk Capture** permission must be enabled in System Settings → Privacy & Security
→ Screen & System Audio Recording. The app is in `~/Applications/GameDesk Capture.app`
and is launched via LaunchServices so the permission also applies from the background.
Setup skips rebuilding if the source and bundle are still the same so the app
identity and permission do not change. The service checks the permission from the
background context before running the detector.

The configuration is in `~/.config/gamedesk/recording.json`; `backend=sunshine`,
`recording_mode=per_match`, and `match_auto` controls the new trigger. `auto_record`
(the old whole-session recorder) and `calibration_armed` remain off. The selected profile
is in `sunshine-profile.json` in the same folder.

Host components are in `%LOCALAPPDATA%\GameDesk\sunshine-trial\Sunshine` and the
Mac client in `~/Library/Application Support/GameDesk/tools/Moonlight.app`. The trial folder
name is kept because pairing certificates and configuration use that path.
`gamedesk record sunshine setup` updates the host helper and capture app from
an already paired Sunshine/Moonlight installation, then disables the trigger
until validation. `record setup` is the old capture path installer; do not use it
to update the Sunshine backend.

Temporary recordings: `~/Movies/GameDesk`. Logs: `~/Library/Logs/gamedesk/recording`.
Upload history: `~/.config/gamedesk/uploads`. SHA256, size, and file location
are checked before deletion. Disk space reserve is kept for export results;
insufficient space holds the upload or ends capture without deleting the source.
The service can be stopped with `launchctl bootout gui/$(id -u)/local.gamedesk.recording`.

### Calibration and verification

UI patterns use labels/layout, not specific club names, strength numbers, or rankings.
Major UI, language, or game aspect ratio changes require
recalibration. Raw data is in `~/Library/Application Support/GameDesk/calibration`.

```sh
gamedesk record calibrate setup
gamedesk record calibrate arm
gamedesk record calibrate status
gamedesk record calibrate stop
gamedesk record calibrate open
```

Calibration is separate from everyday observation: 1280-pixel JPEG once per second and
per-process UDP metadata from ETW, without payload or automatic upload. Default limit
30 minutes, maximum 40 minutes or about 200 MiB. Do not enable it at the same time
as the match trigger; calibration arm replaces the automatic trigger.

Integration verification: 59 unit tests cover intro/end triggers, watcher resume,
single-match pilot, resumable upload, channel/privacy, verified deletion,
export recovery, and not rebuilding the same app. Replay of 836
calibration frames after simulated 720p stream compression produced one intro start and
one full-time stop without a halftime stop. A live background app test recorded
343 frames in 6.05 seconds; a worker kill test produced a closed MP4 that
was successfully recovered. Host lease expiry and reconnection were also tested.
The online pilot successfully started from the intro of both clubs; the first recorded frame
contained Collective Strength and rank/rating. The pilot was stopped after 271.71 seconds
due to lag, so the Full Time stop has not been tested on the live path. The last frame
showed a 30 FPS HUD; the user reported about 40 FPS and confirmed
60 FPS after stop. Moonlight statistics: 0% network drop, 0.01% jitter drop,
latency 1 ms, decode 1.98 ms. This data shows load on the capture/stream path,
but has not yet isolated the CPU/GPU/memory bottleneck. Reports are saved as
`sunshine-pilot-validation.json`, `sunshine-detector-replay.json`,
`sunshine-background-check.json`, and `sunshine-recovery-validation.json`.

### YouTube login from iPhone

`record youtube-link` opens a temporary setup server on the Mac's Tailscale IP,
port `48733`, with a random URL valid for one hour. Enable iPhone Tailscale
to open the link. The server does not listen on the public internet.

For first-time setup, Google needs an OAuth client owned by the app:

1. Enable the YouTube Data API in a Google Cloud project. This installation's project
   is `shariski-playground`.
2. In Google Auth Platform, create a **TVs and Limited Input devices** client named
   GameDesk. If the app is still in Testing, add the YouTube account as a test user.
3. Download the client JSON on the iPhone and select that file on the GameDesk setup page.
4. The page shows a Google link and a user code. Authorize directly in Google,
   choose the **@sirfalski** channel, then return to the GameDesk page to see
   upload status and the result link.

Google device flow requires the `youtube` scope for upload; the `youtube.upload`
scope is not available in this flow. GameDesk uses it for upload, channel
checks, and video verification. The token is stored with `600` permissions on the Mac;
the setup page does not accept a Google password or display an access token.

The app's Google refresh token while the app is in Testing can expire after seven
days. Use In production publishing status for continued personal use
if appropriate for the app configuration, or repeat `record youtube-link` if access expires.
The installed client file can be reused without downloading it again.

`gamedesk record youtube-auth` chooses the flow from the client JSON: a TV/limited
input client without `redirect_uris` uses device code, while a Desktop client uses
a localhost callback and PKCE. The code is displayed in the Terminal and the Google page opens.
`--device` remains available to display the code without opening a browser. Sending
a TV client to the localhost flow can produce `Error 400: invalid_request`.
The app name on the Google page follows the OAuth project branding (for example
Rain Radar), so it can differ from the GameDesk CLI name. After login,
GameDesk verifies the `@sirfalski` channel; run `gamedesk record upload`
to retry the queue manually if needed. Login also restarts the
uploader for jobs marked `auto_upload`, without uploading all old recordings.

For recordings longer than 15 minutes, the channel must also enable long uploads
through [phone verification](https://www.youtube.com/verify). This is separate from OAuth.
`longUploadsStatus=eligible` means the feature is not yet enabled; `allowed` permits
long videos. The uploader checks the channel owner status before sending a video
longer than 900 seconds, then holds the queue in `waiting_channel_verification`
and checks again every 60 seconds. The local file is kept.

The 720p online test produced a 954.595-second recording. The initial upload was accepted, but
the video was not available through the owner API and the channel was still `eligible`. The queue
is already prepared for re-upload after verification, per the
[YouTube guide](https://support.google.com/youtube/answer/71673?hl=en), without
deleting the recording. Do not mark it successful or delete the file until
video verification in a new attempt is complete.

Failed or interrupted uploads do not delete the recording. The resumable session is saved
and retried. Videos still processing, from the wrong channel, or not Unlisted
also do not allow local deletion. Before deletion, the file's size and SHA256
are matched so a changed file is not deleted.

### Performance testing history

Raw UTVideo, FFmpeg NVENC desktop, and FFmpeg QSV desktop lowered game FPS
to about 30, 41, and 46 respectively in their tests. OBS Game Capture/NVENC
used shared textures and the HUD stayed at 60 FPS, but the user felt
stuttering; all four paths were stopped. Portable OBS is not in Startup.

With Sunshine, Windows Graphics Capture and CPU BelowNormal felt worse.
Desktop Duplication with Normal CPU/GPU priority was chosen after trying
900p, 720p, 648p, and 540p. Earlier 540p example: <https://youtu.be/Hx6He1dfaGo>;
648p: <https://youtu.be/tmgMgX12PQI>. The local files for both examples were deleted after
verification. Stream FPS numbers must not be treated as game FPS.

The OBS testing audit found the initial script used `New-Item -Force` on the registry
`HKCU\Software\Microsoft\DirectX\UserGpuPreferences`. On PowerShell 5.1 on
Lenovo, that command deleted existing values if the key already existed;
this was verified using a separate test key. There was no snapshot before setup,
so old entries for other apps cannot be confirmed or restored automatically.
The script has been changed to the `RegistryKey.CreateSubKey` and `SetValue` APIs, which only
change OBS preferences. After the trial was stopped, OBS preferences were removed and
eFootball was explicitly set back to NVIDIA/high performance for
the next launch. Drivers and resolution were not changed by this fix.

## Standalone network monitor

[eFootball Net](efootball_net/README.md) is an independent macOS network utility.
Open `~/Applications/eFootball Net.app` to observe game connections, probe RTT,
packet arrival gaps, and local session history. It does not require the GameDesk
service or recording pipeline, and it does not change routing. The interface,
CLI, and exported labels are in English.

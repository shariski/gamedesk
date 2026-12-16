"""Prepare a private portable OBS profile for a manual, bounded Game Capture trial."""
import json
from pathlib import Path
import subprocess
import tempfile
import uuid
import zipfile

import match_calibration as remote
import recording


def setup():
    remote.powershell("if(Get-Process obs64 -ErrorAction SilentlyContinue){throw 'Tutup OBS sebelum mengubah profil tes.'}")
    scene_id, source_id = str(uuid.uuid4()), str(uuid.uuid4())
    user = '''[General]
FirstRun=true
ConfirmOnExit=false
EnableAutoUpdates=false
LastVersion=520159234
[Basic]
Profile=GameDesk
ProfileDir=GameDesk
SceneCollection=GameDesk
SceneCollectionFile=GameDesk
[BasicWindow]
PreviewEnabled=false
PreviewProgramMode=false
SysTrayEnabled=true
SysTrayWhenStarted=true
WarnBeforeStartingStream=false
WarnBeforeStoppingStream=false
WarnBeforeStoppingRecord=false
'''
    basic = r'''[General]
Name=GameDesk
OpenStatsOnStartup=false
[Video]
BaseCX=1600
BaseCY=900
OutputCX=1600
OutputCY=900
FPSCommon=60
FPSType=0
ColorFormat=NV12
ColorSpace=709
ColorRange=Partial
AdapterIdx=0
ScaleType=bilinear
[Audio]
SampleRate=48000
ChannelSetup=Stereo
DesktopDevice1=default
DesktopDevice2=disabled
AuxDevice1=disabled
AuxDevice2=disabled
AuxDevice3=disabled
[Output]
Mode=Advanced
FilenameFormatting=GameDesk-OBS-%CCYY%MM%DD-%hh%mm%ss
[AdvOut]
Encoder=obs_nvenc_h264_tex
RecType=Standard
RecEncoder=obs_nvenc_h264_tex
RecAudioEncoder=ffmpeg_aac
RecFormat2=mkv
RecFilePath=OUTPUT_PATH
RecTracks=1
Track1Bitrate=160
UseRescale=false
RecUseRescale=false
RecRB=false
'''
    encoder = {'rate_control':'CBR','bitrate':12000,'max_bitrate':12000,'keyint_sec':2,
               'preset':'p1','tune':'ll','multipass':'disabled','profile':'high','device':-1,
               'bf':0,'lookahead':False,'adaptive_quantization':False}
    source = {'name':'eFootball Game Capture','uuid':source_id,'id':'game_capture','versioned_id':'game_capture',
              'settings':{'capture_mode':'window','window':'eFootball:UnrealWindow:eFootball.exe','priority':2,
                          'sli_compatibility':False,'capture_cursor':False,'capture_overlays':False,
                          'limit_framerate':True,'anti_cheat_hook':True,'hook_rate':0},'mixers':0}
    scene = {'name':'eFootball','uuid':scene_id,'id':'scene','versioned_id':'scene','mixers':0,
             'settings':{'id_counter':1,'items':[{'id':1,'name':source['name'],'source_uuid':source_id,
                'visible':True,'locked':True,'pos':{'x':0,'y':0},'scale':{'x':1,'y':1},'rot':0,
                'align':5,'bounds_type':0,'crop_top':0,'crop_bottom':0,'crop_left':0,'crop_right':0}]}}
    collection = {'name':'GameDesk','current_scene':'eFootball','current_program_scene':'eFootball',
                  'scene_order':[{'name':'eFootball'}],'sources':[source,scene],'groups':[],
                  'transitions':[],'current_transition':'Fade','transition_duration':300,'quick_transitions':[],
                  'preview_locked':True,'scaling_enabled':False,
                  'DesktopAudioDevice1':{'id':'wasapi_output_capture','versioned_id':'wasapi_output_capture',
                      'name':'Desktop Audio','settings':{'device_id':'default'},'mixers':255}}
    root = 'config/obs-studio/'
    files = {root+'global.ini':user,root+'user.ini':user,
             root+'basic/profiles/GameDesk/basic.ini':basic,
             root+'basic/profiles/GameDesk/recordEncoder.json':json.dumps(encoder),
             root+'basic/profiles/GameDesk/streamEncoder.json':json.dumps(encoder),
             root+'basic/scenes/GameDesk.json':json.dumps(collection),
             root+'plugin_config/obs-websocket/config.json':json.dumps({'server_enabled':False,'first_load':False,'auth_required':True})}
    with tempfile.TemporaryDirectory(prefix='gamedesk-obs-profile-') as folder:
        archive = Path(folder)/'profile.zip'
        with zipfile.ZipFile(archive,'w') as out:
            for name,value in files.items():out.writestr(name,value)
        subprocess.run(['scp','-q',str(archive),'lenovo:AppData/Local/GameDesk/obs-profile.zip'],check=True)
    subprocess.run(['scp','-q',str(recording.ROOT/'windows/obs-trial.cs'),
                    'lenovo:AppData/Local/GameDesk/recording/obs-trial.cs'],check=True)
    print(remote.powershell(r"""$r=Join-Path $env:LOCALAPPDATA 'GameDesk';$obs=Join-Path $r 'obs';
Expand-Archive -LiteralPath (Join-Path $r 'obs-profile.zip') -DestinationPath $obs -Force;
Remove-Item (Join-Path $r 'obs-profile.zip');
$out=Join-Path $r 'recording\obs-trial-videos';New-Item -ItemType Directory -Force -Path $out|Out-Null;
$profile=Join-Path $obs 'config\obs-studio\basic\profiles\GameDesk\basic.ini';
$text=[IO.File]::ReadAllText($profile).Replace('OUTPUT_PATH',[IO.Path]::GetFullPath($out).Replace([char]92,[char]47));[IO.File]::WriteAllText($profile,$text);
$browser=Join-Path $obs 'obs-plugins\64bit\obs-browser.dll';if(Test-Path $browser){Move-Item $browser ($browser+'.disabled')};
$exe=Join-Path $obs 'bin\64bit\obs64.exe';$key=[Microsoft.Win32.Registry]::CurrentUser.CreateSubKey('Software\Microsoft\DirectX\UserGpuPreferences');
try{$key.SetValue($exe,'GpuPreference=2;',[Microsoft.Win32.RegistryValueKind]::String)}finally{$key.Dispose()};
$capture=Join-Path $r 'recording';Remove-Item (Join-Path $capture 'obs-trial.exe') -ErrorAction SilentlyContinue;Add-Type -Path (Join-Path $capture 'obs-trial.cs') -ReferencedAssemblies @('System.dll','System.Core.dll','System.Web.Extensions.dll') -OutputAssembly (Join-Path $capture 'obs-trial.exe') -OutputType WindowsApplication;
'Portable profile ready: one Game Capture source, preview off, NVENC texture encoder, websocket off.'
""",timeout=45))


if __name__ == '__main__':
    setup()

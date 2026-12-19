"""Build the two Windows x64 plugins from the extracted review sources."""
import os
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parent
NATIVE = ROOT / 'native'
OUT = ROOT / 'out'
UNITS = """runtime_gate runtime_feed inventory_provider creation_receipts provider_sources
effect_probe launch_origin lifecycle_source native_calls native_hook native_ipc live_host
production_host kill_marker growth_feedback general_effects native_ordinary team_observation
flask_source growth_hud transfer_source pickup_observation combo_source rune_balance
backlash_source rune_proc existing_equipment scheduler bootstrap properties""".split()

def main():
    for tool in ('cl.exe','ml64.exe','cargo.exe'):
        if not shutil.which(tool):
            raise SystemExit(f'{tool} missing. Use an x64 Native Tools Command Prompt with Rust MSVC.')
    OUT.mkdir(exist_ok=True)
    asm = OUT / 'native_hook_asm.obj'
    subprocess.run(['ml64.exe','/nologo','/c',f'/I{NATIVE}',f'/Fo{asm}',NATIVE/'native_hook.asm'],
                   cwd=OUT, check=True)
    # Link under the original internal library name, then copy to the ME3 name.
    gate = OUT / 'nightembers_runtime_gate.dll'
    subprocess.run(['cl.exe','/nologo','/O2','/MT','/W4','/WX','/LD',f'/I{NATIVE}',
                    *(NATIVE/(u+'.c') for u in UNITS),asm,'/link','advapi32.lib',
                    f'/OUT:{gate}', f'/IMPLIB:{gate.with_suffix(".lib")}'], cwd=OUT, check=True)
    shutil.copyfile(gate, OUT/'Nightembers.dll')
    env = {k:v for k,v in os.environ.items() if not k.startswith('NRHEX_')}
    env['CARGO_TARGET_DIR'] = str(OUT/'target')
    subprocess.run(['cargo.exe','build','--locked','--release','--lib'],
                   cwd=ROOT/'companion', env=env, check=True)
    shutil.copyfile(OUT/'target/release/NightembersRewards.dll', OUT/'NightembersRewards.dll')
    print('Built both DLLs in', OUT)

if __name__ == '__main__':
    main()

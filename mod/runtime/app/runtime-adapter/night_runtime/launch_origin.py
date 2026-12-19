"""Bind a save namespace to the actual ME3 native initializer, not a profile hint."""
import ntpath
import tomllib
from .backend import Unavailable,Stale
from .protocol import Rejected


def save_namespace(origin,process_started,steam_id):
    if origin.get('status')!=1:raise Unavailable('actual_me3_native_initializer_not_observed')
    if origin.get('process_started')!=process_started:raise Stale('me3_origin_process_changed')
    if type(steam_id) is not int or not steam_id&0xffffffff or steam_id>>56!=1 or (steam_id>>52)&15!=1 or (steam_id>>32)&0xfffff!=1:
        raise Unavailable('actual_steam_account_unavailable')
    config=tomllib.loads(origin['config_text'])
    if config.get('game') not in ('nr','nightreign'):raise Rejected('me3_origin_game_mismatch')
    selected=config.get('savefile')
    online=config.get('start_online') is True
    entries=config.get('natives',[])+config.get('early_natives',[])
    loaded=[ntpath.basename(x.get('path','')).lower() for x in entries if isinstance(x,dict) and x.get('enabled',True)]
    seamless='nrsc.dll' in loaded
    if online and seamless:
        raise Rejected('conflicting_coop_modes')
    # ME3 Manager can append .sl2 to any name. Use the loaded modules for mode.
    if not isinstance(selected,str) or not selected or selected.startswith(' ') or any(c in selected for c in '\\/:*?"<>|'):
        raise Unavailable('explicit_me3_savefile_unavailable')

    if type(config.get('start_online')) is not bool:raise Unavailable('explicit_me3_online_mode_required')
    if selected.rstrip(' .')!=selected or selected in ('.','..') or any(ord(c)<32 for c in selected):raise Rejected('me3_savefile_invalid')
    appdata=origin.get('appdata')
    if not isinstance(appdata,str) or not ntpath.isabs(appdata):raise Unavailable('actual_game_appdata_unavailable')
    actual=ntpath.normcase(ntpath.normpath(origin['self_module']))
    if not ntpath.isabs(actual):raise Rejected('native_origin_module_path_invalid')
    natives=config.get('natives',[])+config.get('early_natives',[])
    matches=[entry for entry in natives if isinstance(entry,dict) and isinstance(entry.get('path'),str) and ntpath.normcase(ntpath.normpath(entry['path']))==actual]
    if len(matches)!=1 or matches[0].get('enabled',True) is not True or matches[0].get('initializer') is not None:
        raise Rejected('actual_me3_attach_does_not_name_this_native')
    if online:
        redirector=origin.get('redirector',{})
        if redirector.get('status')!=1 or redirector.get('process_started')!=process_started:
            raise Unavailable('loaded_redirector_with_me3_owned_save_required')
        module=ntpath.normcase(ntpath.normpath(redirector.get('module','')))
        if not ntpath.isabs(module) or ntpath.basename(module)!='cl_server_redirector.dll':
            raise Rejected('redirector_module_path_invalid')
        redirs=[entry for entry in natives if isinstance(entry,dict) and isinstance(entry.get('path'),str) and
                ntpath.normcase(ntpath.normpath(entry['path']))==module and entry.get('enabled',True) is True and entry.get('initializer') is None]
        if len(redirs)!=1:raise Rejected('actual_me3_attach_redirector_mismatch')
    # me3 resolves all .sl2 opens under Nightreign's normal account directory
    # to this final filename. CLI --savefile has already been resolved here.
    save_path=ntpath.normpath(ntpath.join(appdata,'Nightreign',str(steam_id),selected))
    return {'account':'account:steam:'+str(steam_id),'save_namespace':'save:me3:nightreign:'+ntpath.normcase(save_path),
            'savefile':selected,'save_path':save_path,
            'origin':'actual-me3-attach','process_started':process_started}

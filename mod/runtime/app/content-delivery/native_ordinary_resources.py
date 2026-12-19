"""Resolve original ordinary attachments using independently read-back rows.

This module does not authorize execution or place IDs in the global removable
attachment namespace. Engine behavior and the original override fields remain
outside this offline evidence check.
"""
import copy
import json
import re
import struct
from pathlib import Path

DEFAULT_CATALOG=Path(__file__).resolve().parent/'native-ordinary-catalog.json'
DEFAULT_READBACK=Path(__file__).resolve().parent/'profile-readback.json'
PROFILES=frozenset(('vanilla','arms-anew-moreweapons','sandbox-test'))


def _row(value,size):
    if not isinstance(value,str) or not re.fullmatch(r'[0-9A-Fa-f]{%d}'%(size*2),value):
        raise ValueError('native_ordinary_invalid_row_bytes')
    return bytes.fromhex(value)


class NativeOrdinaryResources:
    """Load once; resolve only the saved, explicitly graded native identity."""
    def __init__(self,catalog=DEFAULT_CATALOG,readback=DEFAULT_READBACK,identity_resources=None):
        try:
            self.path=Path(catalog)
            data=json.loads(self.path.read_text(encoding='utf-8-sig'))
            profiles=json.loads(Path(readback).read_text(encoding='utf-8-sig'))
            self._initialize(data,profiles)
            self._project={}
            if identity_resources is not None:
                identity=json.loads(Path(identity_resources).read_text(encoding='utf-8-sig'))
                if identity.get('schema')!=1 or identity.get('revision')!='2026-10-28-delivery-v1':raise ValueError('native_project_identity_schema')
                project_ids=set()
                for identity_key,entry in identity['identities'].items():
                    if entry.get('kind')!='native_ordinary':continue
                    if (identity_key!=f"attachment.identity.native.{entry['source_attachment_id']}" or
                        type(entry.get('id')) is not int or entry['id']<=0 or entry['id'] in project_ids or entry['id'] in self.ids):
                        raise ValueError('native_project_identity_invalid')
                    project_ids.add(entry['id'])
                    for use in entry['native_uses']:
                        key=use['ordinary_key'];tier=use['tier'];original=self.resolve_resource({'key':key,'quality':tier},{'ordinary':{'key':key,'quality':tier}},tier)
                        if (entry['source_attachment_id']!=original['attachment_id'] or use['source_id']!=original['attachment_id'] or
                            _row(entry['row_hex'],68)!=_row(original['attachment']['row_hex'],68) or
                            use['resource_closure']!=original['resource_closure'] or use['effects']!=original['effects']):
                            raise ValueError('native_project_identity_mismatch')
                        pair=(key,tier)
                        if pair in self._project:raise ValueError('native_project_identity_duplicate')
                        value=copy.deepcopy(original);value['attachment_id']=entry['id'];value['attachment']['ID']=entry['id'];value['source_attachment_id']=original['attachment_id']
                        self._project[pair]=value
                if len(self._project)!=62 or len({v['attachment_id'] for v in self._project.values()})!=48:
                    raise ValueError('native_project_identity_incomplete')
            self.project_entries=copy.deepcopy(self._project)
            self.project_attachments={value['attachment_id']:copy.deepcopy(value['attachment']) for value in self._project.values()}
        except (KeyError,TypeError,IndexError,AttributeError) as exc:
            raise ValueError('native_ordinary_catalog_invalid') from exc

    def _initialize(self,data,profiles):
        if not isinstance(data,dict) or data.get('schema')!=1 or data.get('source',{}).get('version')!='10350000':
            raise ValueError('native_ordinary_catalog_schema_or_source')
        if not isinstance(profiles,dict) or set(profiles)!=PROFILES:
            raise ValueError('native_ordinary_profile_readback_invalid')
        if any(profiles[k].get('version')!=v for k,v in {'vanilla':'10350000','arms-anew-moreweapons':'10350000','sandbox-test':'10340000'}.items()):
            raise ValueError('native_ordinary_profile_source_version')
        if any(p.get('attachmentRowBytes')!=68 or p.get('effectRowBytes')!=1024 for p in profiles.values()):
            raise ValueError('native_ordinary_profile_row_layout')
        def verify(table,ident,raw,size):
            original=_row(raw,size)
            for profile in profiles.values():
                record=profile[table].get(str(ident))
                if not isinstance(record,dict) or record.get('matchesVanilla') is not True or _row(record.get('row_hex'),size)!=original:
                    raise ValueError('native_ordinary_original_readback_mismatch')
            return original
        effects=data['resources']['SpEffectParam']; entries={}
        for entry in data['categories']:
            if entry.get('kind')!='native_attachment_with_original_chain':continue
            key=entry.get('key');variants=entry['original_variants'];tiers=entry['quality_mapping']
            if not isinstance(key,str) or not re.fullmatch(r'native\.[1-9][0-9]*',key) or key in entries:
                raise ValueError('native_ordinary_category_invalid')
            if not isinstance(variants,list) or not variants or not isinstance(tiers,dict) or set(tiers)!={'blue','purple'}:
                raise ValueError('native_ordinary_project_quality_mapping')
            provenance=entry.get('quality_mapping_provenance')
            if not isinstance(provenance,str) or 'project' not in provenance.lower():
                raise ValueError('native_ordinary_project_quality_mapping')
            by_id={}
            for variant in variants:
                ident=variant['attachment_id'];row=variant['source_attachment']
                if type(ident) is not int or ident<=0 or ident in by_id or row.get('ID')!=ident or row.get('isDebuff')!=1:
                    raise ValueError('native_ordinary_attachment_identity')
                by_id[ident]=variant
            for ident in tiers.values():
                if type(ident) is not int or ident not in by_id:raise ValueError('native_ordinary_project_quality_mapping')
                variant=by_id[ident];row=variant['source_attachment']
                raw=verify('attachments',ident,row['row_hex'],68)
                if struct.unpack_from('<i',raw)[0]!=row['onHitSpEffect']:
                    raise ValueError('native_ordinary_attachment_row_anchor')
                closure=variant['resource_closure'];effect_ids=closure.get('SpEffectParam',[])
                if not isinstance(effect_ids,list) or any(type(x) is not int or x<=0 for x in effect_ids) or len(set(effect_ids))!=len(effect_ids):
                    raise ValueError('native_ordinary_effect_closure_invalid')
                if not set(variant['root_effect_ids']).issubset(effect_ids):raise ValueError('native_ordinary_effect_closure_invalid')
                for effect_id in effect_ids:
                    effect_rows=effects[str(effect_id)]
                    if len(effect_rows)!=1 or effect_rows[0]['ID']!=effect_id:raise ValueError('native_ordinary_effect_identity')
                    effect=effect_rows[0];raw=verify('effects',effect_id,effect['row_hex'],1024)
                    if struct.unpack_from('<i',raw)[0]!=effect['iconId']:raise ValueError('native_ordinary_effect_row_anchor')
            entries[key]=(entry,by_id)
        if len(entries)!=31:raise ValueError('native_ordinary_catalog_category_count')
        self._data=data;self._entries=entries
        # Read-only-by-convention projections for A's existing profile builder;
        # resolver validation uses its own isolated data above.
        self.data=copy.deepcopy(data)
        self.entries={key:copy.deepcopy(entry) for key,(entry,_) in entries.items()}
        self.ids={entry['quality_mapping'][q] for entry in self.entries.values() for q in ('blue','purple')}

    def resolve_resource(self,request,affix,quality,*,prefer_project=True):
        if (not isinstance(request,dict) or set(request)!={'key','quality'} or
            type(quality) is not int or quality not in (1,2) or type(request.get('quality')) is not int or not 1<=request['quality']<=quality):
            raise ValueError('native_ordinary_request')
        quality=request['quality']
        ordinary=affix.get('ordinary') if isinstance(affix,dict) else None
        if not isinstance(ordinary,dict) or ordinary.get('key')!=request.get('key') or type(ordinary.get('quality')) is not int or ordinary['quality']!=quality:
            raise ValueError('native_ordinary_saved_identity_mismatch')
        key=request.get('key')
        if not isinstance(key,str) or key not in self._entries:raise ValueError('native_ordinary_category_unavailable')
        if prefer_project and (key,quality) in self._project:return copy.deepcopy(self._project[(key,quality)])
        entry,variants=self._entries[key];ident=entry['quality_mapping']['blue' if quality==1 else 'purple'];variant=variants[ident]
        effect_ids=variant['resource_closure'].get('SpEffectParam',[])
        return {'key':key,'quality':quality,'attachment_id':ident,
                'attachment':copy.deepcopy(variant['source_attachment']),
                'resource_closure':copy.deepcopy(variant['resource_closure']),
                'effects':{str(i):copy.deepcopy(self._data['resources']['SpEffectParam'][str(i)][0]) for i in effect_ids},
                'unresolved_override_fields':copy.deepcopy(variant['unresolved_override_fields'])}

    def resolve(self,request,affix,quality):
        return self.resolve_resource(request,affix,quality)['attachment_id']

    def resolve_original(self,request,affix,quality):
        return self.resolve_resource(request,affix,quality,prefer_project=False)['attachment_id']

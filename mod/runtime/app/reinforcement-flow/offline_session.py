"""Replay facade for the production contract-v1 GameplayCore (no game access).

Old per-item kill replays have no player identity and are intentionally rejected;
translate their evidence to contract events rather than invent player counters.
"""
import argparse
import json
from pathlib import Path
import sys

CORE=Path(__file__).resolve().parent.parent/'gameplay-core'
if str(CORE) not in sys.path:sys.path.insert(0,str(CORE))
from gameplay_core import GameplayCore


class OfflineSession(GameplayCore):
    def __init__(self,path,catalog=None,config=None,rules=None,**kwargs):
        # Catalogs are presentation/native-resource data, not the rule source.
        if config is not None and rules is not None:
            for key in ('blessing_to_blue','blessing_to_purple','twilight_to_purple','purple_to_gold'):
                if rules[key]!=config['reinforcement'][key]:raise ValueError('Compatibility rules differ from frozen configuration')
        super().__init__(path,config,**kwargs)

    def apply(self,event,randbelow=None):
        if event.get('v')!=1:raise ValueError('Contract-v1 player/event identity required; legacy per-item replay is unsupported')
        old=self.randbelow
        try:
            if randbelow is not None:self.randbelow=randbelow
            return self.handle_event(event)
        finally:self.randbelow=old


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('events',type=Path);parser.add_argument('--database',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();session=OfflineSession(args.database)
    try:
        events=[json.loads(line) for line in args.events.read_text(encoding='utf-8-sig').splitlines() if line.strip()]
        args.output.write_text(json.dumps([session.handle_event(e) for e in events],ensure_ascii=False,indent=2),encoding='utf-8')
    finally:session.close()

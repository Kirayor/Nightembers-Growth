"""Translate observed weapon changes into non-executable branch previews."""
import json
from pathlib import Path
from capture_items import compare, DEFAULT_CATALOG
from upgrade_policy import active_catalog
from weapon_upgrade_route import route_upgrade


def preview(before, after, catalog, rules):
    delta = compare(before, after)
    if not delta['comparable']:
        raise ValueError(delta['reason'])
    effects = {e['attach']: e for e in active_catalog(catalog)['effects']}
    records = {r['handle']: r for r in before['records']}
    events = []
    for change in delta['changed']:
        # Only the exact single-word pattern observed in the sandbox is supported.
        changes = change['changes']
        if not change['same_address'] or len(changes) != 1:
            continue
        word = changes[0]
        if word['offset'] != 12 or word['after'] != word['before'] + 1:
            continue
        matches = [m for m in change['before_affixes'] if m['offset'] == 32 and m['value'] in effects]
        if len(matches) != 1 or change['before_affixes'] != change['after_affixes']:
            continue
        source = effects[matches[0]['value']]
        record = records[change['handle']]
        event_key = json.dumps([before['pid'], before['process_started'], before['manager'],
                               record['handle'], record['address'], record['words']], separators=(',', ':'))
        route = route_upgrade(word['before'], word['after'], source['quality'], rules)
        if route['action'] != 'upgrade_affix':
            events.append(dict(event_key=event_key, handle=change['handle'],
                               before_definition=word['before'], after_definition=word['after'],
                               source_attach=source['attach'], source_name=source['name'],
                               route=route, branches=[], confirmed_kills=None,
                               retained_benefit=None, executable=False, game_applied=False,
                               blockers=[route['reason']] if route['action'] == 'blocked' else []))
            continue
        key = 'twilight_to_purple' if source['negative'] else ('blessing_to_blue' if source['quality'] == 0 else 'blessing_to_purple')
        branches = []
        for branch, probability in rules[key].items():
            candidates = []
            if branch != 'darknight':
                for effect in effects.values():
                    if effect['archetype'] != source['archetype'] or effect['quality'] != source['quality'] + 1:
                        continue
                    if bool(effect['negative']) != (branch == 'twilight'):
                        continue
                    if source['negative'] and sorted(effect['negativeFields']) != sorted(source['negativeFields']):
                        continue
                    candidates.append(dict(attach=effect['attach'], name=effect['name'],
                                           cap_kills=effect['capKills'], cap_fields=effect['fields'],
                                           negative_fields=effect['negativeFields'],
                                           negative_description=effect.get('negativeDescription', '')))
            branches.append(dict(branch=branch, probability=probability, candidates=candidates,
                                 available=bool(candidates)))
        record = records[change['handle']]
        # Session-local evidence key, deliberately not a durable weapon identity.
        event_key = json.dumps([before['pid'], before['process_started'], before['manager'],
                               record['handle'], record['address'], record['words']], separators=(',', ':'))
        events.append(dict(event_key=event_key, handle=change['handle'],
                           before_definition=word['before'], after_definition=word['after'],
                           source_attach=source['attach'], source_name=source['name'], branches=branches, route=route,
                           confirmed_kills=None, retained_benefit=None, executable=False, game_applied=False,
                           blockers=['kill_count_unknown',
                                     'durable_identity_unverified', 'write_adapter_unverified']))
    return dict(events=events, missing=delta['missing'], appeared=delta['appeared'],
                note='候选分支预览；上限不是当前收益。未抽取结果，未写入游戏。')


def save_preview(path, result):
    """Merge repeated observations without generating duplicate events or draws."""
    path = Path(path)
    old = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {'events': []}
    events = {e['event_key']: e for e in old['events']}
    for event in result['events']:
        if event['event_key'] in events and events[event['event_key']] != event:
            raise ValueError('Same observation has conflicting preview data; preserve existing evidence')
        events[event['event_key']] = event
    output = result | {'events': list(events.values())}
    path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding='utf-8')
    return output


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('before'); parser.add_argument('after'); parser.add_argument('output')
    parser.add_argument('--catalog', default=str(DEFAULT_CATALOG))
    args = parser.parse_args()
    read = lambda p: json.loads(Path(p).read_text(encoding='utf-8-sig'))
    result = preview(read(args.before), read(args.after), read(args.catalog), read(Path(__file__).with_name('upgrade_rules.json')))
    saved = save_preview(args.output, result)
    print(json.dumps({'events': len(saved['events']), 'game_applied': False, 'file': args.output}, ensure_ascii=False))

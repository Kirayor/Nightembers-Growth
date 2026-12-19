"""Summarize a recorded parry test without inferring gameplay events."""
import argparse
from collections import Counter
import json
from pathlib import Path

from .parry_observations import describe
from .protocol import Rejected, canonical


def summarize(path):
    seen = {}
    paths = Counter()
    reactions = Counter()
    accepted = duplicates = gaps = sequence = unpaired = changed = 0
    finished = None
    source = None
    for line in Path(path).read_text(encoding='utf-8-sig').splitlines():
        row = json.loads(line)
        kind = row.get('kind')
        if kind == 'source':
            if source is not None:
                raise Rejected('parry_review_multiple_sources')
            source = row
        elif kind == 'source_loss':
            gaps += 1
        elif kind == 'finished':
            finished = row
        elif kind == 'native_observation':
            if source is None or finished is not None:
                raise Rejected('parry_review_record_order')
            raw = row['raw']
            key = (raw['entry']['thread'], raw['call_id'])
            encoded = canonical(raw)
            if key in seen:
                if seen[key] != encoded:
                    raise Rejected('parry_review_conflicting_call')
                duplicates += 1
                continue
            if raw['sequence'] <= sequence:
                raise Rejected('parry_review_sequence_order')
            if raw['sequence'] != sequence + 1:
                gaps += 1
            sequence = raw['sequence']
            seen[key] = encoded
            d = describe(raw)  # Stored descriptions never override raw facts.
            paths[d['call_path']] += 1
            unpaired += not d['paired']
            if d['native_accepted'] and d['local_source'] and d['parry_packet']:
                accepted += 1
                reactions[str(d['after']['reaction_kind'])] += 1
            a, b = d['source_before'], d['source_after']
            if a and b and a['equipment_readable'] and b['equipment_readable']:
                changed += a['selected_handles'] != b['selected_handles']
        else:
            raise Rejected('parry_review_unknown_record')
    if source is None:
        raise Rejected('parry_review_source_missing')
    if finished is not None and finished.get('last_sequence') != sequence:
        gaps += 1
    return dict(recorded_calls=len(seen), duplicate_rows=duplicates,
                native_local_parry_accepts=accepted, call_paths=dict(paths),
                accepted_reactions=dict(reactions), unpaired_calls=unpaired,
                equipment_changed_calls=changed, sequence_gaps_observed=bool(gaps),
                has_finished_record=finished is not None,
                pending_calls_at_finish=finished.get('status', {}).get('pending') if finished else None,
                canonical_events=0, shield_source_verified=False,
                note='Counts native calls, not verified shield-parry successes. Packet addresses are not deduplication keys.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    text = json.dumps(summarize(args.input), ensure_ascii=False, indent=2)
    if args.output:
        with args.output.open('x', encoding='utf-8') as stream:
            stream.write(text + '\n')
    print(text)


if __name__ == '__main__':
    main()

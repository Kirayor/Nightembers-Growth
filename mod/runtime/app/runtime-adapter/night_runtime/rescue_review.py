"""Summarize a recorded rescue test without inferring gameplay events."""
import argparse
from collections import Counter
import json
from pathlib import Path

from .rescue_observations import describe
from .protocol import Rejected, canonical


def summarize(path):
    seen = {}
    transitions = Counter()
    contributors = Counter()
    accounts = Counter()
    recovered = duplicates = gaps = sequence = unpaired = unstable = 0
    finished = None
    source = None
    for line in Path(path).read_text(encoding='utf-8-sig').splitlines():
        row = json.loads(line)
        kind = row.get('kind')
        if kind == 'source':
            if source is not None:
                raise Rejected('rescue_review_multiple_sources')
            source = row
        elif kind == 'source_loss':
            gaps += 1
        elif kind == 'finished':
            finished = row
        elif kind == 'native_observation':
            if source is None or finished is not None:
                raise Rejected('rescue_review_record_order')
            raw = row['raw']
            key = (raw['entry']['thread'], raw['call_id'])
            encoded = canonical(raw)
            if key in seen:
                if seen[key] != encoded:
                    raise Rejected('rescue_review_conflicting_call')
                duplicates += 1
                continue
            if raw['sequence'] <= sequence:
                raise Rejected('rescue_review_sequence_order')
            if raw['sequence'] != sequence + 1:
                gaps += 1
            sequence = raw['sequence']
            seen[key] = encoded
            d = describe(raw)  # Stored descriptions never override raw facts.
            transitions[d['observation']] += 1
            unpaired += raw['state'] != 1
            unstable += not d['stable_actor']
            if d['native_hp_recovery']:
                recovered += 1
                contributors[d['contributor_relation']] += 1
                if d['recipient_account']:accounts[d['recipient_account']]+=1
        else:
            raise Rejected('rescue_review_unknown_record')
    if source is None:
        raise Rejected('rescue_review_source_missing')
    if finished is not None and finished.get('last_sequence') != sequence:
        gaps += 1
    return dict(recorded_transitions=len(seen), duplicate_rows=duplicates,
                native_hp_recoveries=recovered, transitions=dict(transitions),
                recovery_contributors=dict(contributors), local_recipient_recoveries=dict(accounts), unpaired_calls=unpaired,
                unstable_actor_calls=unstable, sequence_gaps_observed=bool(gaps),
                has_finished_record=finished is not None,
                pending_calls_at_finish=finished.get('status', {}).get('pending') if finished else None,
                canonical_events=0, completion_ready=False,
                note='Counts paired native state and HP changes, not gameplay-verified revival events. Actor addresses are not rescue identities.')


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

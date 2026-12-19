"""Route weapon quality changes separately from affix quality; no game writes."""


def route_upgrade(before_definition, after_definition, affix_quality, rules):
    # Explicit families only: do not decode arbitrary item IDs by their last digit.
    for family in rules.get('weapon_definition_families', []):
        definitions = family['definitions']
        if before_definition not in definitions or after_definition not in definitions:
            continue
        before = definitions.index(before_definition)
        after = definitions.index(after_definition)
        if after != before + 1:
            return dict(action='blocked', reason='non_adjacent_weapon_upgrade')
        if affix_quality != before:
            return dict(action='blocked', reason='weapon_affix_quality_mismatch',
                        weapon_quality_before=before, weapon_quality_after=after)
        if after == 3:
            if rules.get('purple_to_gold') != 'preserve_affix_and_growth':
                return dict(action='blocked', reason='gold_policy_missing')
            return dict(action='preserve', weapon_quality_before=before,
                        weapon_quality_after=after, target_affix_quality=2,
                        reroll=False, affix_writes=[], growth_writes=[],
                        native_weapon_stats='unchanged_by_bridge',
                        darknight_tail='continue_existing_rule')
        return dict(action='upgrade_affix', weapon_quality_before=before,
                    weapon_quality_after=after, target_affix_quality=after)
    return dict(action='blocked', reason='weapon_quality_mapping_unknown')

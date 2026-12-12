"""Look up a documented climate classification for exactly the same EPW bytes."""
from collections import defaultdict


def by_epw(catalog):
    allowed = {item['climate'] for item in catalog.get('global_bundle', {}).get('classes', ())}
    classifications = defaultdict(set)
    documented = {}
    for site_id, site in sorted(catalog['sites'].items()):
        checksum = (site.get('weather') or {}).get('sha256')
        climate = site.get('climate')
        if not checksum or not climate:
            continue
        classifications[checksum].add(climate)
        basis = (site.get('climate_basis') or '').strip()
        if climate in allowed and basis and site.get('eligible', True):
            documented.setdefault(checksum, dict(climate=climate, basis=basis,
                                                  site_id=site_id, name=site.get('name', site_id)))
    return {key: ref for key, ref in documented.items() if len(classifications[key]) == 1}

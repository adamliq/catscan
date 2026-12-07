#!/usr/bin/env python3
"""Imports the Environment log-collection baseline page's embedded data into
Cat Scan's Microsoft Events data.

Source: the `baselineData` object embedded in the published baseline page
(https://adamliq.github.io/microsoftcloud-trace/environment-log-collection-baseline-v32.html).
Save the page and pass its path. The page's own planning state
(requirements, verification status, environment profiles) lives in each
visitor's browser and is not imported: only the catalogue data is.

It writes two things:

1. Six columns of windows/data/cloud_logs.csv, joined on
   (resource_type, category), case-insensitively, against the baseline's
   "Azure diagnostic settings" groups:
     log_analytics_table   the category's Log Analytics table
     export_cost           Yes/No: the "costs to export" flag
     portal_service        Azure portal service name(s), '; '-separated
     portal_categories     Azure portal category/categories, '; '-separated
     portal_path           the portal click path to Diagnostic settings
     portal_match_method   how the baseline mapped the resource type to the
                           portal service (exactType, parentType,
                           serviceName, portalHub, inferred)
     portal_notes          the baseline's resource-type note (retired,
                           preview, prerequisites)
   Rows without a match get these columns blank. Existing rows are never
   added or removed by this script.

2. windows/data/coverage_matrices.json: the baseline's per-platform
   evidence-source matrices (rows = platform scopes, columns = evidence
   sources, cells = coverage/validation/mapping guidance).

Then run `python3 tools/build_cloud_logs.py` to sync index.html and
cloud_logs.json with the updated CSV.

Usage:
    python3 tools/import_log_collection_baseline.py PAGE.html
"""
import argparse
import csv
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CLOUD_LOGS_CSV = REPO_ROOT / 'windows' / 'data' / 'cloud_logs.csv'
MATRICES_JSON = REPO_ROOT / 'windows' / 'data' / 'coverage_matrices.json'
SOURCE_URL = 'https://adamliq.github.io/microsoftcloud-trace/environment-log-collection-baseline-v32.html'

# Reference links in the baseline that no longer resolve (checked
# 2026-12-07); dropped on import until the baseline itself is corrected.
DEAD_LINKS = {
    'https://learn.microsoft.com/en-us/rest/API/monitor/alertsmanagement/alerts/gethistory',
}

BASELINE_COLUMNS = ['log_analytics_table', 'export_cost', 'portal_service', 'portal_categories',
                    'portal_path', 'portal_match_method', 'portal_notes']


def load_baseline(page_path):
    html = Path(page_path).read_text(encoding='utf-8')
    m = re.search(r'const baselineData\s*=\s*', html)
    if not m:
        raise ValueError('no `const baselineData=` found in the page')
    data, _ = json.JSONDecoder().raw_decode(html, m.end())
    return data


def clean(s):
    return re.sub(r'\s+', ' ', str(s or '')).strip()


def diagnostic_index(data):
    idx = {}
    for g in data['groups']:
        if g.get('kind') != 'diagnostic':
            continue
        for c in g['children']:
            values = {
                'log_analytics_table': clean(c.get('table')),
                'export_cost': 'Yes' if c.get('cost') else 'No',
                'portal_service': '; '.join(clean(s) for s in g.get('portalServices') or []),
                'portal_categories': '; '.join(clean(s) for s in g.get('portalCategories') or []),
                'portal_path': clean(g.get('portal')),
                'portal_match_method': clean(g.get('matchMethod')),
                'portal_notes': clean(g.get('notes')),
            }
            for rt in c.get('resourceTypes') or []:
                # the baseline wraps a few retired-service category names in
                # markdown backticks; cloud_logs.csv doesn't
                key = (rt.lower(), clean(c['title']).replace('`', '').lower())
                if key in idx and idx[key] != values:
                    raise ValueError(f'conflicting baseline values for {key}')
                idx[key] = values
    return idx


def build_matrices(data):
    matrices = {}
    for g in data['groups']:
        if g.get('kind') != 'source':
            continue
        for c in g['children']:
            key = c['matrix']
            mx = matrices.setdefault(key, {'key': key, 'platform': g['platform'], 'columns': {}, 'rows': {}, 'cells': []})
            col, row = c['col'], c['row']
            if mx['columns'].setdefault(col, clean(g['title'])) != clean(g['title']):
                raise ValueError(f'matrix {key} column {col} has two titles')
            r = mx['rows'].setdefault(row, {'title': clean(c['title']), 'description': clean(c.get('description'))})
            if r['title'] != clean(c['title']):
                raise ValueError(f'matrix {key} row {row} has two titles')
            mx['cells'].append({
                'row': row, 'col': col,
                'mapping': clean(c.get('mapping')),
                'coverage': clean(c.get('coverage')),
                'validation': clean(c.get('validation')),
                'mapping_scope': clean(c.get('mappingScope')),
                'resource_types': [clean(t) for t in c.get('resourceTypes') or []],
                'links': [clean(u) for u in c.get('links') or [] if clean(u) not in DEAD_LINKS],
            })
    out = []
    for mx in sorted(matrices.values(), key=lambda m: m['platform'].lower()):
        out.append({
            'key': mx['key'],
            'platform': mx['platform'],
            'columns': [mx['columns'][i] for i in sorted(mx['columns'])],
            'rows': [mx['rows'][i] for i in sorted(mx['rows'])],
            'cells': sorted(mx['cells'], key=lambda c: (c['row'], c['col'])),
        })
        cols, rows = sorted(mx['columns']), sorted(mx['rows'])
        if cols != list(range(len(cols))) or rows != list(range(len(rows))):
            raise ValueError(f"matrix {mx['key']} has non-contiguous row/column indexes")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('page', help='saved copy of the baseline HTML page')
    args = ap.parse_args()
    data = load_baseline(args.page)

    with open(CLOUD_LOGS_CSV, newline='', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        fieldnames = list(reader.fieldnames)
        rows = list(reader)
    for col in BASELINE_COLUMNS:
        if col not in fieldnames:
            fieldnames.append(col)
    idx = diagnostic_index(data)
    matched = set()
    for r in rows:
        key = (r['resource_type'].lower(), r['category'].lower())
        vals = idx.get(key)
        for col in BASELINE_COLUMNS:
            r[col] = vals[col] if vals else ''
        if vals:
            matched.add(key)
    with open(CLOUD_LOGS_CSV, 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, lineterminator='\r\n')
        w.writeheader()
        w.writerows(rows)
    unmatched = sorted(set(idx) - matched)
    print(f'cloud_logs.csv: {len(matched)} of {len(rows)} rows enriched; '
          f'{len(unmatched)} baseline categories with no catalogue row')
    for k in unmatched:
        print('  unmatched baseline category:', k, file=sys.stderr)

    matrices = build_matrices(data)
    doc = {
        'title': 'Coverage matrices - evidence sources per platform scope',
        'source': SOURCE_URL,
        'source_version': str(data.get('version', '')),
        'note': ('Planning guidance, not a live configuration scan. Each cell says which evidence source '
                 'covers a platform scope, what it covers, and how to validate collection. Imported from '
                 'the Environment log-collection baseline by tools/import_log_collection_baseline.py.'),
        'matrices': matrices,
    }
    MATRICES_JSON.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'coverage_matrices.json: {len(matrices)} matrices, '
          f'{sum(len(m["cells"]) for m in matrices)} cells')


if __name__ == '__main__':
    main()

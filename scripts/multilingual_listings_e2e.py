"""Listings in several languages E2E - STIR's own HTTP APIs only (stir-doc/MULTILINGUAL_LISTINGS.md).

1. A listing is published with its default language and translations; the view returns both.
2. Search finds it by the words of a translation, not only of the default text.
3. An edit without languages (a client that does not know them) keeps them; one with languages replaces them.
4. Invalid languages are refused: without a default language, twice, in the default language, an unknown code.
5. Only the owner can change the languages; translations are not part of the listing revision.

Isolated development fixtures only: needs STIR_COMPOSE_PROJECT (never stir-dev, see multitenant.py)
and STIR_TEST_URL. Exit code 1 on any failure.
"""
import json
import sys
import urllib.parse
from multitenant import sql
from negotiation_execution_integrity_e2e import call
from smoke import request
from structured_terms_e2e import Square

RESULTS = []


def check(name, ok, detail=''):
    RESULTS.append((name, ok))
    print(('PASS  ' if ok else 'FAIL  ') + name + (f'  [{detail}]' if detail else ''), flush=True)


def body(s, version=None, **extra):
    value = {'direction': 'OFFER', 'title': f'Invoicing SaaS {s.suffix}', 'description': 'A monthly subscription', 'category': 'general',
             'resourceKind': 'service'} | extra
    if version is not None:
        value['version'] = version
    return value


def main():
    s = Square()
    token = s.vecina['accessToken']
    print('\n== 1-2. Published in several languages, found in any of them')
    word = f'facturacion{s.suffix}'
    listing = request(s.base + '/listings', 'POST', body(s, defaultLocale='en', translations=[
        {'locale': 'es', 'title': f'SaaS de facturación {word}', 'description': 'Una suscripción mensual'},
        {'locale': 'ca', 'title': 'SaaS de facturació', 'description': 'Una subscripció mensual'}]), token, 201)
    read = request(s.base + f"/listings/{listing['id']}", 'GET', None, s.marcos['accessToken'])
    check('1. the view carries the default language and each translation, in order',
          read['defaultLocale'] == 'en' and [t['locale'] for t in read['translations']] == ['ca', 'es']
          and read['translations'][1]['title'].startswith('SaaS de facturación'), json.dumps(read['translations'])[:160])
    found = request(s.base + '/listings?' + urllib.parse.urlencode({'q': word}), 'GET', None, s.marcos['accessToken'])
    check('2. search finds the listing by the words of a translation', [row['id'] for row in found['content']] == [listing['id']])

    print('\n== 3. Edits keep or replace the languages')
    kept = request(s.base + f"/listings/{listing['id']}", 'PUT', body(s, read['version'], title=f'Invoicing SaaS {s.suffix} v2'), token)
    check('3a. an edit that states no languages keeps them', kept['defaultLocale'] == 'en' and len(kept['translations']) == 2)
    replaced = request(s.base + f"/listings/{listing['id']}", 'PUT', body(s, kept['version'], defaultLocale='es',
                       translations=[{'locale': 'en', 'title': 'Invoicing', 'description': 'Monthly'}]), token)
    check('3b. an edit with languages replaces them', replaced['defaultLocale'] == 'es' and [t['locale'] for t in replaced['translations']] == ['en'])

    print('\n== 4. Invalid languages')
    for name, extra in (('without a default language', {'translations': [{'locale': 'es', 'title': 'a', 'description': 'b'}]}),
                        ('a language twice', {'defaultLocale': 'en', 'translations': [{'locale': 'es', 'title': 'a', 'description': 'b'}] * 2}),
                        ('in the default language', {'defaultLocale': 'es', 'translations': [{'locale': 'es', 'title': 'a', 'description': 'b'}]}),
                        ('an unknown code', {'defaultLocale': 'Spanish'})):
        status, _ = call(s.base + '/listings', 'POST', body(s, **extra), token)
        check(f'4. refused: {name}', status == 400, f'HTTP {status}')

    print('\n== 5. Owner only; revisions unchanged')
    status, _ = call(s.base + f"/listings/{listing['id']}", 'PUT', body(s, replaced['version'], defaultLocale='en', translations=[]), s.marcos['accessToken'])
    check('5a. someone else cannot change the languages', status == 403, f'HTTP {status}')
    revision = sql(f"select canonical_json from stir.listing_revision where listing_id='{listing['id']}' order by revision_number desc limit 1;")
    check('5b. the listing revision keeps its format and holds no translation',
          'STIR-LISTING-REVISION-JCS-2' in revision and 'translations' not in revision and 'facturaci' not in revision, revision[:120])

    failed = [name for name, ok in RESULTS if not ok]
    print(f'\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed')
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()

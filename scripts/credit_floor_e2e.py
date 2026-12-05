"""Local development only. Real HTTP proof of the governed credit floor (stir-doc CREDIT_FLOOR_POLICY.md):
the floor is community policy with an author, a reason and a review date, within constitutional bounds,
and osTRIS applies it to real accounts.

Proves, over the real Shell, STIR and osTRIS on an isolated stack:
- every participant reads the floor in force with its provenance (platform default first);
- only the community authority sets it directly, never a plain member or the platform superuser, and
  never outside the constitutional bounds or without a reason;
- the policy reaches the real osTRIS accounts, including later activations;
- a tightened floor stops further payments by an account already below it, but that account can
  still receive (a new floor never moves a balance and never forces anyone to pay back);
- once ordinary governance is on, the direct path is refused and a change is a proposal voted by the
  electorate.
Seven-key amendments to the bounds are proven at the PostgreSQL level (SevenKeysCryptoTest,
OrdinaryGovernancePostgresTest); a real vote's deadline cannot be fast-forwarded over HTTP.
"""
import datetime
import uuid
from smoke import ROOT, request
from multitenant import sql
from economic_exchange_e2e import PERMISSIONS, make_user, activate_economic, open_and_accept, run_exchange, sign_authorization

AUTHORITY = PERMISSIONS + ['stir.references.read', 'stir.governance.manage', 'stir.governance.vote']
MEMBER = PERMISSIONS + ['stir.references.read', 'stir.governance.vote']

def day(offset):
    return (datetime.datetime.now(datetime.timezone.utc).date() + datetime.timedelta(days=offset)).isoformat()

def main():
    admin = request('/api/shell/v1/auth/login', 'POST', {'email': 'admin@stir.test',
        'password': (ROOT/'.local/secrets/login_password').read_text().strip()})['accessToken']
    suffix = uuid.uuid4().hex[:8]
    tenant = sql(f"select tenant_id from idax_core.tenant_create('stir-credit-{suffix}','STIR Credit {suffix}','active',false);")
    shell = f'/api/shell/v1/tenants/{tenant}'
    def role(key, permissions):
        row = request(shell+'/roles', 'POST', {'key': key+suffix, 'name': key, 'description': 'Credit floor E2E fixture', 'enabled': True}, admin, (200, 201))
        request(shell+'/roles/'+row['id']+'/permissions', 'PUT', permissions, admin)
        return row['id']
    authority_role, member_role = role('credit-authority-', AUTHORITY), role('credit-member-', MEMBER)
    ana = make_user(admin, tenant, authority_role, 'ana', suffix)
    pedro = make_user(admin, tenant, member_role, 'pedro', suffix)
    # Community authority while ordinary governance is off = tenant owner/admin (not the custom role).
    sql(f"update idax_core.tenant_user set role='admin' where tenant_id='{tenant}' and user_id='{ana['user']['id']}';")
    a, p = ana['accessToken'], pedro['accessToken']
    base = f'/api/stir/tenants/{tenant}'
    for session, name in [(a, 'Ana'), (p, 'Pedro')]:
        request(base+'/participants/me', 'PUT', {'displayName': name+' '+suffix, 'bio': 'E2E', 'location': 'Girona'}, session)
    request(base+'/economic/marketplace/bootstrap', 'POST', {'communityName': 'Credit '+suffix, 'unitCode': 'CRD', 'unitScale': 0}, a)

    # --- Before any decision: the platform default, said to be a default ---
    view = request(base+'/credit-floor', token=p)
    assert view['governed'] is False and view['creditFloorMinor'] == '-100000' and view['policy'] is None, view
    assert view['bounds'] == {'lowestAllowedMinor': '-100000', 'reviewMaxDays': 365, 'constitutionVersion': 0, 'fromConstitution': False}, view
    ana_key = activate_economic(base, ana)
    assert request(base+'/economic/me', token=a)['creditFloor'] == '-100000'

    # --- Who may set it, and within what ---
    good = {'creditFloorMinor': '-200', 'reviewBy': day(90), 'explanation': 'Start small while the community learns'}
    request(base+'/credit-floor', 'PUT', good, p, expected=403)
    request(base+'/credit-floor', 'PUT', good, admin, expected=(401, 403, 404))
    for bad, code in [({**good, 'creditFloorMinor': '-100001'}, 'CREDIT_FLOOR_BELOW_CONSTITUTION'),
                      ({**good, 'creditFloorMinor': '50'}, 'CREDIT_FLOOR_INVALID'),
                      ({**good, 'reviewBy': day(366)}, 'CREDIT_FLOOR_REVIEW_DATE'),
                      ({**good, 'explanation': ' '}, 'CREDIT_FLOOR_EXPLANATION_REQUIRED')]:
        refused = request(base+'/credit-floor', 'PUT', bad, a, expected=400)
        assert code in str(refused), (code, refused)

    applied = request(base+'/credit-floor', 'PUT', good, a)
    policy = applied['policy']
    assert applied['governed'] is True and applied['creditFloorMinor'] == '-200', applied
    assert policy['version'] == 1 and policy['decided_via'] == 'COMMUNITY_AUTHORITY' and policy['proposed_by'] == ana['user']['id'], policy
    assert policy['accounts_updated'] == 1 and policy['ostris_policy_version'] == 1, policy
    assert request(base+'/economic/me', token=a)['creditFloor'] == '-200', 'applied to the existing account'
    pedro_key = activate_economic(base, pedro)
    assert request(base+'/economic/me', token=p)['creditFloor'] == '-200', 'a later activation gets the governed floor'

    # --- Pedro pays 150 (allowed under -200), then the floor is tightened to -100 ---
    agreement, _ = open_and_accept(base, ana, pedro, 'OFFER', 'Tomatoes '+suffix, 'home', 150, None)
    assert run_exchange(base, pedro, ana, agreement['id'], pedro_key, ana_key)['executionState'] == 'COMMITTED'
    assert request(base+'/economic/me', token=p)['balanceProjection'] == '-150'
    tighter = request(base+'/credit-floor', 'PUT', {'creditFloorMinor': '-100', 'reviewBy': day(30), 'explanation': 'Tighter after the first month'}, a)
    assert tighter['policy']['version'] == 2 and tighter['policy']['accounts_updated'] == 2
    pedro_me = request(base+'/economic/me', token=p)
    assert pedro_me['creditFloor'] == '-100' and pedro_me['balanceProjection'] == '-150', 'no balance is moved by a policy'

    # Pedro, below the new floor, cannot pay further ...
    more, _ = open_and_accept(base, ana, pedro, 'OFFER', 'More tomatoes '+suffix, 'home', 10, None)
    request(base+f"/agreements/{more['id']}/trade/activate", 'POST', {}, a)
    for session, (private_key, _, credential_id) in [(p, pedro_key), (a, ana_key)]:
        payload = request(base+f"/agreements/{more['id']}/trade/signing-payload", token=session)
        request(base+f"/agreements/{more['id']}/trade/authorizations", 'POST',
            {'credentialId': credential_id, 'signatureBase64url': sign_authorization(private_key, payload['authorizationPayload'])}, session)
    refused = request(base+f"/agreements/{more['id']}/trade/commit", 'POST', {}, a, expected=422)
    assert 'CREDIT_FLOOR_EXCEEDED' in str(refused), refused
    # ... but can still receive.
    incoming, _ = open_and_accept(base, ana, pedro, 'WANTED', 'Bicycle repair '+suffix, 'general', 20, None)
    assert run_exchange(base, pedro, ana, incoming['id'], pedro_key, ana_key)['executionState'] == 'COMMITTED'
    assert request(base+'/economic/me', token=p)['balanceProjection'] == '-130', 'receiving is always possible'

    # --- Ordinary governance on: the direct path is refused, a change is a vote ---
    community = view['communityId']
    gov = base+'/references/governance/ordinary'
    for member in [ana['user']['id'], pedro['user']['id']]:
        request(gov+'/members/'+community+'/'+member, 'POST', {}, a, 200)
    request(gov+'/settings/'+community, 'PUT', {'enabled': True}, a)
    request(gov+'/policy/'+community, 'POST', {'quorumNumerator': 1, 'quorumDenominator': 2, 'approvalNumerator': 2,
        'approvalDenominator': 3, 'votingWindowHours': 1, 'abstentionRule': 'COUNTS_TOWARD_QUORUM_NOT_APPROVAL', 'explanation': 'v0.1'}, a)
    request(base+'/credit-floor', 'PUT', good, a, expected=409)
    assert request(base+'/credit-floor', token=p)['ordinaryGovernanceEnabled'] is True
    request(gov+'/proposals/community/'+community+'/credit-floor', 'POST', {**good, 'creditFloorMinor': '-200000'}, p, expected=400)
    proposal = request(gov+'/proposals/community/'+community+'/credit-floor', 'POST',
        {'creditFloorMinor': '-300', 'reviewBy': day(180), 'explanation': 'More room for newcomers'}, p)
    assert proposal['proposal_type'] == 'CREDIT_FLOOR_POLICY_CHANGE' and proposal['electorateSize'] == 2, proposal
    request(gov+'/proposal/'+proposal['id']+'/vote', 'POST', {'choice': 'APPROVE'}, a)
    request(gov+'/proposal/'+proposal['id']+'/vote', 'POST', {'choice': 'APPROVE'}, admin, expected=(401, 403, 404))
    assert request(gov+'/proposal/'+proposal['id'], token=p)['votesAPPROVE'] == 1
    history = request(base+'/credit-floor/history', token=p)
    assert [h['version'] for h in history] == [2, 1] and history[0]['explanation'] == 'Tighter after the first month'
    print('PASS HTTP CREDIT FLOOR: default shown as a default; only the community authority sets it, within the '
          'constitution and with a reason; applied to real osTRIS accounts and later activations; a tightened floor '
          'stops payments but never receipts and moves no balance; with ordinary governance on, only a vote changes it.')

if __name__ == '__main__':
    main()

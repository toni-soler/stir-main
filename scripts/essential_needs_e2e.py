"""Local development only. Real HTTP proof of essential needs (stir-doc ESSENTIAL_NEEDS.md): the community
authority names essential needs with a declared access and its cost; the owner of an open need claims it
privately; only the authority (never the claimant, a member or the superuser) verifies it; everyone else
sees only the verified badge, never the statement; the claimant is told; with ordinary governance on, the
policy changes only by vote.
"""
import datetime
import uuid
from smoke import ROOT, request
from multitenant import sql
from credit_floor_e2e import AUTHORITY, MEMBER
from economic_exchange_e2e import make_user

def day(offset):
    return (datetime.datetime.now(datetime.timezone.utc).date() + datetime.timedelta(days=offset)).isoformat()

FOOD = {'code': 'FOOD', 'name': 'Food', 'reason': 'Nobody in the square goes without a meal', 'scope': 'Basic groceries for a household',
        'access': 'PRIORITY', 'accessNote': 'Needs are served before other wants of the same kind', 'cost': 'Other buyers may wait a little longer'}

def main():
    admin = request('/api/shell/v1/auth/login', 'POST', {'email': 'admin@stir.test',
        'password': (ROOT/'.local/secrets/login_password').read_text().strip()})['accessToken']
    suffix = uuid.uuid4().hex[:8]
    tenant = sql(f"select tenant_id from idax_core.tenant_create('stir-ess-{suffix}','STIR Essential {suffix}','active',false);")
    shell = f'/api/shell/v1/tenants/{tenant}'
    def role(key, permissions):
        row = request(shell+'/roles', 'POST', {'key': key+suffix, 'name': key, 'description': 'Essential needs E2E fixture', 'enabled': True}, admin, (200, 201))
        request(shell+'/roles/'+row['id']+'/permissions', 'PUT', permissions, admin)
        return row['id']
    authority_role, member_role = role('ess-authority-', AUTHORITY + ['stir.references.publish']), role('ess-member-', MEMBER)
    ana = make_user(admin, tenant, authority_role, 'ana', suffix)
    pedro = make_user(admin, tenant, member_role, 'pedro', suffix)
    carla = make_user(admin, tenant, member_role, 'carla', suffix)
    sql(f"update idax_core.tenant_user set role='admin' where tenant_id='{tenant}' and user_id='{ana['user']['id']}';")
    a, p, c = ana['accessToken'], pedro['accessToken'], carla['accessToken']
    base = f'/api/stir/tenants/{tenant}'
    ess = base+'/essential-needs'
    request(base+'/economic/marketplace/bootstrap', 'POST', {'communityName': 'Essential '+suffix, 'unitCode': 'ESS', 'unitScale': 2}, a)

    # The community names its essential needs, with the cost stated; nobody else can.
    assert request(ess+'/policy', token=p)['policy'] is None
    policy = {'categories': [FOOD], 'reviewBy': day(120)}
    request(ess+'/policy', 'PUT', policy, p, expected=403)
    request(ess+'/policy', 'PUT', policy, admin, expected=(401, 403, 404))
    assert 'ESSENTIAL_CATEGORY_TEXT' in str(request(ess+'/policy', 'PUT', {'categories': [{**FOOD, 'cost': ''}], 'reviewBy': day(120)}, a, expected=400))
    named = request(ess+'/policy', 'PUT', policy, a)['policy']
    assert named['version'] == 1 and named['categories'][0]['access'] == 'PRIORITY', named

    # Pedro publishes a need and claims it, privately. Only the owner of an open need may.
    need = request(base+'/listings', 'POST', {'direction': 'WANTED', 'title': 'Groceries for the week', 'description': 'A basic basket',
        'category': 'general', 'resourceKind': 'physical'}, p, 201)
    offer = request(base+'/listings', 'POST', {'direction': 'OFFER', 'title': 'Spare bread', 'description': 'Two loaves',
        'category': 'general', 'resourceKind': 'physical'}, p, 201)
    secret = 'Three children and no income this month'
    request(ess+'/claims', 'POST', {'listingId': need['id'], 'categoryCode': 'FOOD', 'statement': secret}, c, expected=403)
    assert 'ESSENTIAL_NOT_A_NEED' in str(request(ess+'/claims', 'POST', {'listingId': offer['id'], 'categoryCode': 'FOOD', 'statement': secret}, p, expected=409))
    assert 'ESSENTIAL_CATEGORY_UNKNOWN' in str(request(ess+'/claims', 'POST', {'listingId': need['id'], 'categoryCode': 'YACHT', 'statement': secret}, p, expected=400))
    claim = request(ess+'/claims', 'POST', {'listingId': need['id'], 'categoryCode': 'FOOD', 'statement': secret}, p)
    assert claim['status'] == 'PENDING' and claim['policyVersion'] == 1
    request(ess+'/claims', 'POST', {'listingId': need['id'], 'categoryCode': 'FOOD', 'statement': secret}, p, expected=409)
    assert request(ess+'/listings/'+need['id'], token=c) is None, 'a pending claim shows nothing'

    # Only the community authority sees pending claims and decides; never a member or the superuser.
    request(ess+'/claims/pending', token=c, expected=403)
    pending = request(ess+'/claims/pending', token=a)
    assert [x['statement'] for x in pending] == [secret]
    request(ess+'/claims/'+claim['id']+'/decision', 'POST', {'decision': 'VERIFIED', 'note': ''}, c, expected=403)
    request(ess+'/claims/'+claim['id']+'/decision', 'POST', {'decision': 'VERIFIED', 'note': ''}, admin, expected=(401, 403, 404))
    assert 'ESSENTIAL_NOTE_REQUIRED' in str(request(ess+'/claims/'+claim['id']+'/decision', 'POST', {'decision': 'DECLINED', 'note': ''}, a, expected=400))
    request(ess+'/claims/'+claim['id']+'/decision', 'POST', {'decision': 'VERIFIED', 'note': 'Confirmed with the neighbourhood association'}, a)

    # Everyone sees the badge and the declared access; nobody but the claimant sees the statement or the note.
    badge = request(ess+'/listings/'+need['id'], token=c)
    assert badge['verified'] is True and badge['categoryName'] == 'Food' and badge['access'] == 'PRIORITY', badge
    assert secret not in str(badge) and 'association' not in str(badge) and pedro['user']['id'] not in str(badge)
    assert need['id'] in request(ess+'/listings?ids='+need['id']+','+offer['id'], token=c)
    mine = request(ess+'/claims/mine', token=p)
    assert mine[0]['status'] == 'VERIFIED' and mine[0]['decisionNote'] == 'Confirmed with the neighbourhood association'
    assert request(ess+'/claims/mine', token=c) == []
    told = sql(f"select count(*) from stir.notification where tenant_id='{tenant}' and recipient_user_id='{pedro['user']['id']}' and type='ESSENTIAL_CLAIM_DECIDED';")
    assert str(told).strip() == '1', told
    assert request(base+'/charter', token=c)['known']['essentialCategories'] == 1

    # Ordinary governance on: the policy changes only by vote.
    community = request(ess+'/policy', token=a)['communityId']; gov = base+'/references/governance/ordinary'
    for member in [ana['user']['id'], pedro['user']['id']]:
        request(gov+'/members/'+community+'/'+member, 'POST', {}, a, 200)
    request(gov+'/settings/'+community, 'PUT', {'enabled': True}, a)
    request(gov+'/policy/'+community, 'POST', {'quorumNumerator': 1, 'quorumDenominator': 2, 'approvalNumerator': 2, 'approvalDenominator': 3,
        'votingWindowHours': 1, 'abstentionRule': 'COUNTS_TOWARD_QUORUM_NOT_APPROVAL', 'explanation': 'v0.1'}, a)
    request(ess+'/policy', 'PUT', policy, a, expected=409)
    proposal = request(gov+'/proposals/community/'+community+'/essential-needs', 'POST', {'categories': [{**FOOD, 'access': 'TURNS'}], 'reviewBy': day(200)}, p)
    assert proposal['proposal_type'] == 'ESSENTIAL_NEEDS_POLICY_CHANGE'
    print('PASS HTTP ESSENTIAL NEEDS: the authority names needs with access and cost; the owner of an open need claims it privately; '
          'only the authority verifies (not a member, not the superuser); the public sees only the verified badge; the claimant is told; '
          'with ordinary governance on, the policy changes only by vote.')

if __name__ == '__main__':
    main()

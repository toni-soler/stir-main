"""Local development only. Real HTTP proof of who decides what (stir-doc COMMUNITY_CHARTER.md): every
participant reads the overview; only the community authority states the community's scope while ordinary
governance is off, never a member or the platform superuser; the overview reflects the statement, the
credit floor, objections and votes; once ordinary governance is on, the statement changes only by vote.
"""
import datetime
from smoke import ROOT, request
from credit_floor_e2e import AUTHORITY, MEMBER
from economic_exchange_e2e import make_user
from multitenant import sql
import uuid

def day(offset):
    return (datetime.datetime.now(datetime.timezone.utc).date() + datetime.timedelta(days=offset)).isoformat()

def main():
    admin = request('/api/shell/v1/auth/login', 'POST', {'email': 'admin@stir.test',
        'password': (ROOT/'.local/secrets/login_password').read_text().strip()})['accessToken']
    suffix = uuid.uuid4().hex[:8]
    tenant = sql(f"select tenant_id from idax_core.tenant_create('stir-charter-{suffix}','STIR Charter {suffix}','active',false);")
    shell = f'/api/shell/v1/tenants/{tenant}'
    def role(key, permissions):
        row = request(shell+'/roles', 'POST', {'key': key+suffix, 'name': key, 'description': 'Charter E2E fixture', 'enabled': True}, admin, (200, 201))
        request(shell+'/roles/'+row['id']+'/permissions', 'PUT', permissions, admin)
        return row['id']
    ana = make_user(admin, tenant, role('charter-authority-', AUTHORITY), 'ana', suffix)
    pedro = make_user(admin, tenant, role('charter-member-', MEMBER), 'pedro', suffix)
    sql(f"update idax_core.tenant_user set role='admin' where tenant_id='{tenant}' and user_id='{ana['user']['id']}';")
    a, p = ana['accessToken'], pedro['accessToken']
    base = f'/api/stir/tenants/{tenant}'
    request(base+'/economic/marketplace/bootstrap', 'POST', {'communityName': 'Charter '+suffix, 'unitCode': 'CHR', 'unitScale': 2}, a)

    view = request(base+'/charter', token=p)
    assert view['statement'] is None and view['communityAuthority'] == 'WORKSPACE_OWNERS_AND_ADMINS', view
    assert view['sevenKeys']['bootstrapped'] is False and view['readyForFirstAgreement'] is False, view
    assert view['creditFloor'] is None and view['caseReview']['configured'] is False

    statement = {'scope': 'Goods and services between neighbours of the square', 'exclusions': 'Rent, wages and anything paid by an employer',
                 'initialConvention': 'NO_NUMBER', 'conventionNote': 'We start without numbers and learn from our first agreements', 'reviewBy': day(180)}
    request(base+'/charter/statement', 'PUT', statement, p, expected=403)
    request(base+'/charter/statement', 'PUT', statement, admin, expected=(401, 403, 404))
    for bad, code in [({**statement, 'scope': 'short'}, 'CHARTER_SCOPE_REQUIRED'), ({**statement, 'initialConvention': 'GOLD'}, 'CHARTER_CONVENTION_INVALID'),
                      ({**statement, 'reviewBy': day(800)}, 'CHARTER_REVIEW_DATE')]:
        assert code in str(request(base+'/charter/statement', 'PUT', bad, a, expected=400))
    stated = request(base+'/charter/statement', 'PUT', statement, a)
    assert stated['statement']['version'] == 1 and stated['statement']['decided_via'] == 'COMMUNITY_AUTHORITY', stated
    assert stated['readyForFirstAgreement'] is True, 'no number at all is a valid starting point'

    # The overview follows the rest of the community's decisions.
    request(base+'/credit-floor', 'PUT', {'creditFloorMinor': '-20000', 'reviewBy': day(10), 'explanation': 'Small start'}, a)
    definition = request(base+'/references', 'POST', {'name': 'Bread', 'scope': 'One plain 500g loaf', 'attributes': {}, 'quantityBasis': '1', 'quantityUnit': 'loaf'}, a)
    request(base+'/references/'+definition['id']+'/objections', 'POST', {'ground': 'CATEGORY', 'statement': 'A 500 g loaf is too narrow a category'}, p)
    view = request(base+'/charter', token=p)
    assert view['creditFloor']['version'] == 1 and view['known']['definitions'] == 1 and view['pending']['openObjections'] == 1, view
    assert {r['what'] for r in view['pending']['reviews']} == {'CHARTER', 'CREDIT_FLOOR'}, view['pending']

    # Ordinary governance on: the statement changes only by vote.
    community = view['communityId']; gov = base+'/references/governance/ordinary'
    for member in [ana['user']['id'], pedro['user']['id']]:
        request(gov+'/members/'+community+'/'+member, 'POST', {}, a, 200)
    request(gov+'/settings/'+community, 'PUT', {'enabled': True}, a)
    request(gov+'/policy/'+community, 'POST', {'quorumNumerator': 1, 'quorumDenominator': 2, 'approvalNumerator': 2, 'approvalDenominator': 3,
        'votingWindowHours': 1, 'abstentionRule': 'COUNTS_TOWARD_QUORUM_NOT_APPROVAL', 'explanation': 'v0.1'}, a)
    request(base+'/charter/statement', 'PUT', statement, a, expected=409)
    proposal = request(gov+'/proposals/community/'+community+'/charter', 'POST', {**statement, 'initialConvention': 'TIME'}, p)
    assert proposal['proposal_type'] == 'COMMUNITY_CHARTER_CHANGE' and proposal['electorateSize'] == 2
    view = request(base+'/charter', token=p)
    assert view['communityAuthority'] == 'ELECTORATE' and view['ordinaryGovernance']['electorateSize'] == 2 and view['proposed']['openVotes'] == 1, view
    assert [h['version'] for h in request(base+'/charter/history', token=p)] == [1]
    print('PASS HTTP COMMUNITY CHARTER: every participant reads who decides what; only the community authority states the scope '
          '(not a member, not the superuser, never outside the rules); the overview follows the credit floor, references, objections '
          'and votes; with ordinary governance on, the statement changes only by vote.')

if __name__ == '__main__':
    main()

"""Local development only. Real HTTP proof of reference objections (stir-doc REFERENCE_OBJECTIONS.md):
any reader objects to a community value reference; only the community authority answers, with reasons;
the platform superuser cannot answer by being one; the answer is public, the objector's identity is
not; the objector is notified; nothing in the reference changes.
"""
import uuid
from smoke import ROOT, request
from multitenant import sql
from community_references_e2e import fixtures

def main():
    tenant, base, ana, pedro, carlos, bea, binding = fixtures()
    admin = request('/api/shell/v1/auth/login', 'POST', {'email': 'admin@stir.test',
        'password': (ROOT/'.local/secrets/login_password').read_text().strip()})['accessToken']
    a, p, c = ana['accessToken'], pedro['accessToken'], carlos['accessToken']
    definition = request(base+'/references', 'POST', {'name': 'Bread 500g', 'scope': 'One plain 500g loaf',
        'attributes': {}, 'quantityBasis': '1', 'quantityUnit': 'loaf'}, a)
    ref = base+'/references/'+definition['id']
    proposal = request(ref+'/proposals', 'POST', {'kind': 'CONVENTION', 'lowerValue': '3', 'upperValue': '4',
        'explanation': 'Assembly convention, not an observed price', 'origin': 'Community assembly', 'validDays': 90}, a)
    request(base+'/references/proposals/'+proposal['id']+'/publish', 'POST', {'decision': 'Initial assembly decision'}, a)
    before = request(ref+'/history', token=p)

    # Any reader objects; the objection points at the reference in force.
    raised = request(ref+'/objections', 'POST', {'ground': 'BAND', 'statement': 'The band ignores the bakery prices in the old town'}, p)
    assert raised['status'] == 'OPEN' and raised['mine'] is True and raised['reference_id'] == before[0]['id'], raised
    for bad, code in [({'ground': 'PRICE', 'statement': 'whatever this is'}, 'OBJECTION_GROUND_INVALID'),
                      ({'ground': 'VALUE', 'statement': 'short'}, 'OBJECTION_STATEMENT_REQUIRED')]:
        assert code in str(request(ref+'/objections', 'POST', bad, c, expected=400))

    # Another reader sees it, but not who raised it; the other tenant sees nothing.
    seen = request(ref+'/objections', token=c)[0]
    assert 'objector_user_id' not in seen and seen['mine'] is False and seen['statement'].startswith('The band'), seen
    request(f"/api/stir/tenants/{tenant}/references/{definition['id']}/objections", token=bea['accessToken'], expected=(403, 404))

    # Only the community authority answers: not a plain member, not the platform superuser.
    answer = {'outcome': 'PARTLY_UPHELD', 'reasoning': 'The old town bakeries were outside the evidence window; the policy will be reviewed', 'followUp': 'POLICY_REVIEW'}
    request(base+'/references/objections/'+raised['id']+'/answer', 'POST', answer, c, expected=403)
    request(base+'/references/objections/'+raised['id']+'/answer', 'POST', answer, admin, expected=(401, 403, 404))
    assert 'OBJECTION_FOLLOW_UP_REQUIRED' in str(request(base+'/references/objections/'+raised['id']+'/answer', 'POST',
        {**answer, 'outcome': 'UPHELD', 'followUp': 'NONE'}, a, expected=400))
    answered = request(base+'/references/objections/'+raised['id']+'/answer', 'POST', answer, a)
    assert answered['status'] == 'ANSWERED' and answered['outcome'] == 'PARTLY_UPHELD' and answered['objector_user_id'] == pedro['user']['id'], answered
    request(base+'/references/objections/'+raised['id']+'/answer', 'POST', answer, a, expected=409)
    request(base+'/references/objections/'+raised['id']+'/withdraw', 'POST', {}, p, expected=409)

    # The answer is public; the objector is notified; the reference itself did not change.
    public = request(ref+'/objections', token=c)[0]
    assert public['reasoning'] == answer['reasoning'] and public['follow_up'] == 'POLICY_REVIEW'
    told = sql(f"select count(*) from stir.notification where tenant_id='{tenant}' and recipient_user_id='{pedro['user']['id']}' "
               f"and type='OBJECTION_ANSWERED' and reference_type='REFERENCE' and reference_id='{definition['id']}';")
    assert str(told).strip() == '1', told
    assert request(ref+'/history', token=p) == before, 'an answer never rewrites the reference'
    assert request(ref+'/objections/summary', token=p) == {'open': 0, 'answered': 1}

    # The objector withdraws their own open objection; nobody else can; three open at most.
    second = request(ref+'/objections', 'POST', {'ground': 'ELIGIBILITY', 'statement': 'Gifts between neighbours were counted as sales'}, p)
    request(base+'/references/objections/'+second['id']+'/withdraw', 'POST', {}, c, expected=403)
    assert request(base+'/references/objections/'+second['id']+'/withdraw', 'POST', {}, p)['status'] == 'WITHDRAWN'
    for i in range(3):
        request(ref+'/objections', 'POST', {'ground': 'OTHER', 'statement': f'Objection number {i} about this reference'}, c)
    assert 'OBJECTION_LIMIT' in str(request(ref+'/objections', 'POST', {'ground': 'OTHER', 'statement': 'One objection too many'}, c, expected=409))
    print('PASS HTTP REFERENCE OBJECTIONS: any reader objects; only the community authority answers, with reasons and a '
          'follow-up, never a member or the superuser; the answer is public and the objector\'s identity is not; the '
          'objector is notified; the reference is untouched; withdrawal and the open-objection limit hold.')

if __name__ == '__main__':
    main()

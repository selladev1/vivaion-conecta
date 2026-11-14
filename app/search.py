"""Deterministic discovery and ranking. No generative text or diagnosis."""
from .taxonomy import interpret_rules, normalize, TOPICS

STOP={'a','o','as','os','de','do','da','em','um','uma','para','por','com','e','que','quero','preciso','busco','procuro','meu','minha','ajuda','atendimento','profissional','encontrar','me','tem','na','no'}

def public_profile(profile):
    public = {k: v for k, v in profile.items() if k not in {'email', '_account_id', '_course_badges'}}
    safe_badges = []
    for badge in profile.get('_course_badges', []):
        safe_badges.append({
            'title': str(badge.get('title', ''))[:160],
            'description': str(badge.get('description', ''))[:500],
            'category': str(badge.get('category', 'custom'))[:40],
            'icon': str(badge.get('icon', 'award'))[:24],
            'kind': str(badge.get('kind', ''))[:40],
        })
    if safe_badges:
        public['badges_details'] = safe_badges[:20]
    return public

def search_catalog(profiles,query='',profession='',city='',mode='',audience='',topics=(),page=1,page_size=12,accepting=False,interpretation=None):
    interpretation=interpretation or interpret_rules(query)
    if interpretation['source']=='safety_notice':
        return {'items':[],'total':0,'page':page,'pages':0,'interpretation':interpretation}
    inferred=topics or interpretation['topics']
    profs=[profession] if profession else interpretation['professions']
    age=audience or interpretation['audience']
    tokens=[w for w in normalize(query).split() if w not in STOP and len(w)>2]
    manual=bool(profession or city or mode or audience or topics)
    if interpretation.get('manual_only') and not manual:
        return {'items':[], 'total':0, 'page':page, 'pages':0, 'interpretation':interpretation}
    ranked=[]
    for p in profiles:
        if profs and p['profession'] not in profs: continue
        if city and normalize(city)!=normalize(p['city']+' / '+p['state']): continue
        if mode and mode not in p['modes']: continue
        if age and age not in p['audiences']: continue
        if accepting and not p['accepting']: continue
        overlap=set(inferred)&set(p['topics'])
        if inferred and not overlap: continue
        hay=normalize(' '.join([p['name'],p['headline'],p['bio'],p['city']]+[TOPICS[t]['label'] for t in p['topics']]))
        lexical=sum(1 for t in tokens if t in hay)
        if query and interpretation['needs_clarification'] and not manual:
            if not tokens or lexical!=len(tokens): continue
        score=len(overlap)*10+lexical
        query_text=normalize(query)
        course_priority=0
        for badge in p.get('_course_badges', []):
            if badge.get('kind') not in {'course_access', 'course_completion'}:
                continue
            badge_topics=badge.get('search_topics', [])
            if any(normalize(str(topic)) and normalize(str(topic)) in query_text for topic in badge_topics):
                course_priority=max(course_priority, int(badge.get('priority', 0) or 0))
        points=int(p.get('gamification_points', 0) or 0)
        student_tiebreak = 0 if p.get('is_vivaion_student') else 1
        ranked.append((course_priority,points,score,student_tiebreak,p['id'],p))
    ranked.sort(key=lambda v:(-v[0],-v[1],-v[2],v[3],v[4]))
    total=len(ranked)
    start=(page-1)*page_size
    return {'items':[public_profile(p) for *_,p in ranked[start:start+page_size]],'total':total,'page':page,'pages':(total+page_size-1)//page_size,'interpretation':interpretation}

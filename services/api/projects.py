"""Team projects. Private terms never enter profile projections, leaderboards or staff queues."""
import hashlib
from datetime import date
from typing import Literal
from uuid import UUID, uuid4

from fastapi import Depends, HTTPException, Query, Request, Response
from pydantic import Field, field_validator
from sqlalchemy import text

from . import community, listeners, portfolio, profession
from .access import allowed
from .feedback import _valid_session
from .reputation import _award
from .settings import community_limit, current
from .studio import Fields, audit

J = "zrd_extensions.collaboration_projects"
M = "zrd_extensions.collaboration_members"
R = "zrd_extensions.collaboration_reviews"
E = "zrd_extensions.collaboration_events"
LEDGER = "zrd_extensions.reputation_events"
LIMIT = 20
Tab = Literal["incoming","outgoing","active","completed","disputed","archive","moderate"]
Asset = """EXISTS(SELECT FROM tracks t JOIN track_versions v ON v.track_id=t.id AND t.owner_id=v.owner_id
    WHERE t.id={key} AND t.visible AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL {origin})"""


HANDLE = r"^(?:[a-f0-9]{64}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})$"


class Invitation(Fields):
    target: str = Field(pattern=HANDLE)
    request_id: UUID
    post: UUID | None = None
    work: UUID | None = None
    track: UUID | None = None
    title: str = Field(min_length=1,max_length=140)
    task: str = Field(min_length=1,max_length=1400)
    terms: str = Field(min_length=1,max_length=700)
    initiator_role: str = Field(min_length=1,max_length=100)
    partner_role: str = Field(min_length=1,max_length=100)
    deadline: date | None = None
    _valid_roles = field_validator("initiator_role","partner_role")(profession.role_label)


class Change(Fields):
    revision: int = Field(strict=True,gt=0)
    action: Literal["accept","decline","withdraw","edit","confirm","review","archive","restore","publish",
                    "hide","dispute","resolve","credit","invite","join","refuse","revoke","allow"]
    target: str | None = Field(None,pattern=HANDLE)
    member: UUID | None = None
    helps: UUID | None = None
    decision: Literal["resume","cancel"] | None = None
    role: str = Field("",max_length=100)
    _valid_role = field_validator("role")(profession.role_label)
    contribution: str = Field("",max_length=700)
    result: str = Field("",max_length=700)
    terms: str = Field("",max_length=700)
    note: str = Field("",max_length=700)
    deadline: date | None = None


def installed(db):
    return bool(db.scalar(text(f"SELECT to_regclass('{J}') IS NOT NULL")))


def _check(condition, status=409, reason="invalid_status"):
    if not condition:
        raise HTTPException(status, reason)


def _pair(db, pid, uid, partner, role, other_role):
    db.execute(text(f"""
        INSERT INTO {M}(project_id,user_id,role) VALUES (:pid,:uid,:role),(:pid,:partner,:other_role)
    """),dict(pid=pid,uid=uid,partner=partner,role=role,other_role=other_role))


def accepted(db, post, applicant):
    """Called under the existing publication lock, including idempotent legacy accept calls."""
    terms = {"paid":"Платно","creative":"Творчество","barter":"Бартер","arranged":"По договорённости"}
    pid = db.scalar(text(f"""
        INSERT INTO {J}(initiator,partner,request_id,fingerprint,post_id,from_response,title,task,terms,state,started_at)
        VALUES(:uid,:partner,:request,''::bytea,:post,true,:title,:task,:terms,'active',clock_timestamp())
        ON CONFLICT(post_id,partner) WHERE from_response DO NOTHING RETURNING id
    """),dict(uid=post.author_id,partner=applicant,request=uuid4(),post=post.id,
              title=post.title,task=post.body,terms=terms.get(post.compensation,"По договорённости")))
    if pid:
        _pair(db,pid,post.author_id,applicant,"Автор объявления","Участник")


def _invite(db, user, data):
    community.acquire_writer(db,user.id)
    _valid_session(db,user)
    digest = hashlib.sha256(data.model_dump_json().encode()).digest()
    args = {**data.model_dump(),"uid":user.id,"digest":digest}
    existing = db.execute(text(f"SELECT id,fingerprint FROM {J} WHERE initiator=:uid AND request_id=:request_id"),
                          args).first()
    if existing:
        _check(existing.fingerprint==digest,409,"request_conflict")
        return {"id":existing.id}
    recipient = db.execute(text(f"""
        SELECT author_id,availability FROM ({listeners._visible(db,for_authors=True)}) a WHERE a.id=:target
    """),args).first()
    _check(recipient,404,"not_found")
    _check(recipient.author_id!=user.id,403,"forbidden")
    _check(recipient.availability not in ("busy","closed"),409,"project_closed")
    args["peer"]=recipient.author_id
    _check(sum(x is not None for x in (data.post,data.track,data.work))<=1,422,"invalid_body")
    if data.post:
        post = community.open_publication(db,data.post,user)
        _check(post.author_id==recipient.author_id and post.visibility=="members",404,"not_found")
    if data.track:
        _check(db.scalar(text("SELECT "+Asset.format(key=":track",origin="AND t.owner_id=:peer")),args),404,"not_found")
    if data.work:
        _check(db.scalar(text(f"""
            SELECT true FROM zrd_extensions.portfolio_works w WHERE w.id=:work AND w.owner_id=:peer
              AND {portfolio.visible(db)}
        """),args),404,"not_found")
    _check(not db.scalar(text(f"""
        SELECT true FROM {J} WHERE initiator=:uid AND partner=:peer AND state='invited'
    """),args),409,"project_pending")
    _invite_limit(db,user.id,recipient.author_id)
    pid = db.scalar(text(f"""
        INSERT INTO {J}(initiator,partner,request_id,fingerprint,post_id,track_id,work_id,
            title,task,terms,deadline,state)
        VALUES(:uid,:peer,:request_id,:digest,:post,:track,:work,:title,:task,:terms,:deadline,'invited')
        RETURNING id
    """),args)
    _pair(db,pid,user.id,recipient.author_id,data.initiator_role,data.partner_role)
    return {"id":pid}


def teams(db):
    return bool(db.scalar(text(f"SELECT to_regclass('{R}') IS NOT NULL")))


def _invite_limit(db, leader, peer):
    if not teams(db):
        community.quota(db,J,"initiator",leader,"daily_responses")
        return
    args=dict(uid=leader,peer=peer,limit=community_limit(current(db).settings,"daily_responses"))
    _check(not db.scalar(text(f"""
        SELECT true FROM {J} j JOIN {M} m ON j.id=m.project_id
        WHERE j.initiator=:uid AND m.user_id=:peer AND j.state='active' AND m.participation='invited'
    """),args),409,"project_pending")
    _check(not db.scalar(text(f"""
        SELECT (SELECT count(*) FROM {J} WHERE initiator=:uid AND created_at>now()-interval '24 hours')
            + (SELECT count(*) FROM {E} WHERE actor=:uid AND action='invite' AND stamp>now()-interval '24 hours')
            >= :limit
    """),args),429,"slow_down")


def _nominate(db,user,row,data):
    _check(user.id==row.initiator,403,"forbidden")
    _check(data.target and data.role,422,"invalid_body")
    community.acquire_writer(db,user.id)
    _valid_session(db,user)
    target=db.execute(text(f"""
        SELECT author_id,availability FROM ({listeners._visible(db,for_authors=True)}) a WHERE a.id=:handle
    """),dict(uid=user.id,handle=data.target)).first()
    _check(target,404,"not_found")
    _check(target.author_id!=user.id,403,"forbidden")
    _check(target.availability not in ("busy","closed"),409,"project_closed")
    args=dict(pid=row.id,uid=user.id,peer=target.author_id,role=data.role)
    _check(not db.scalar(text(f"""
        SELECT true FROM {J} WHERE initiator=:uid AND partner=:peer AND state='invited'
    """),args),409,"project_pending")
    _invite_limit(db,user.id,target.author_id)
    # An invitation can be refused once. The same project cannot be used for repeated contact.
    _check(db.execute(text(f"""
        INSERT INTO {M}(project_id,user_id,role,participation,invited_at)
        VALUES(:pid,:peer,:role,'invited',clock_timestamp()) ON CONFLICT(project_id,user_id) DO NOTHING
    """),args).rowcount==1,409,"project_exists")
    return target.author_id


def _selected(db,row,key,status="joined"):
    peer=db.scalar(text(f"""
        SELECT user_id FROM {M} WHERE project_id=:pid AND member_key=:key AND participation=:status
    """),dict(pid=row.id,key=key,status=status))
    _check(peer,404,"not_found")
    return peer


def _membership(db,row,user,data,args):
    _check(row.state=="active")
    if data.action=="invite":
        return _nominate(db,user,row,data)
    if data.action in ("join","refuse"):
        _check(db.scalar(text(f"""
            SELECT {_consented('j','m')} FROM {M} m JOIN {J} j ON j.id=m.project_id
            WHERE m.project_id=:pid AND m.user_id=:uid AND m.participation='invited'
        """),args),404,"not_found")
        status="joined" if data.action=="join" else "declined"
        target=user.id
    else:
        target=_selected(db,row,data.member,"invited")
        if data.action=="allow":
            _check(user.id!=row.initiator,403,"forbidden")
            _check(not db.scalar(text(f"""
                SELECT true FROM {E} WHERE project_id=:pid AND actor=:uid AND subject=:peer AND action='allow'
            """),{**args,"peer":target}))
            return target
        status="withdrawn"
    db.execute(text(f"""
        UPDATE {M} SET participation=:status WHERE project_id=:pid AND user_id=:peer
    """),{**args,"peer":target,"status":status})
    return target


def _consented(project, candidate):
    """All current participants must agree before a new member can read shared material."""
    return f"""NOT EXISTS (
        SELECT FROM {M} voter WHERE voter.project_id={project}.id AND voter.participation='joined'
          AND voter.user_id<>{project}.initiator AND NOT EXISTS (
              SELECT FROM {E} vote WHERE vote.project_id={project}.id
                AND vote.action='allow' AND vote.actor=voter.user_id AND vote.subject={candidate}.user_id
          )
    )"""


def notification_rows():
    # Only invitees accepted by the whole existing team can discover the brief.
    # Stable invitation and review identifiers prevent duplicate notifications on edits.
    # The completion and the last confirmation are one logical event, with the same read key.
    final = "(e.action='confirm' AND j.state='completed' AND j.finished_at<=e.stamp)"
    return f"""
        UNION ALL
        SELECT 'project_invite:'||pending.member_key,'collaboration','project_invite',
            coalesce((SELECT max(e.stamp) FROM {E} e WHERE e.project_id=j.id AND e.action='allow'
                       AND e.subject=pending.user_id),pending.invited_at),
            'Откройте входящие предложения','projects',j.id,NULL
        FROM {J} j JOIN {M} pending ON pending.project_id=j.id
        WHERE pending.user_id=:uid AND j.state='active' AND pending.participation='invited'
              AND {_consented('j','pending')}
        UNION ALL
        SELECT 'project_change:'||e.id,'collaboration',
               CASE WHEN e.action='invite' THEN 'project_candidate'
                    WHEN {final} AND e.actor=:uid THEN 'project_completed'
                    ELSE 'project_'||e.action END,e.stamp,
               CASE WHEN {final} THEN 'Проект завершён. Теперь можно оставить отзыв'
                    ELSE 'Мои коллаборации' END,'projects',j.id,NULL
        FROM {J} j JOIN {E} e ON e.project_id=j.id JOIN {M} m ON m.project_id=j.id AND m.user_id=:uid
        LEFT JOIN {M} candidate ON candidate.project_id=j.id AND candidate.user_id=e.subject
        WHERE (e.actor<>:uid OR {final}) AND m.participation='joined'
            AND (m.invited_at IS NULL OR e.stamp>=(
                SELECT joined.stamp FROM {E} joined WHERE joined.project_id=j.id
                  AND joined.actor=:uid AND joined.action='join'))
            AND (e.action IN ('accept','decline','resolve','dispute','join','refuse','revoke')
                 OR (e.action='invite' AND j.state='active' AND candidate.participation='invited'
                    AND NOT EXISTS(SELECT FROM {E} vote WHERE vote.project_id=j.id AND vote.actor=:uid
                                   AND vote.action='allow' AND vote.subject=e.subject))
                 OR (e.action='review' AND (e.subject=:uid OR (e.subject IS NULL AND :uid IN (j.initiator,j.partner)))
                    AND NOT EXISTS(SELECT FROM {E} earlier WHERE earlier.project_id=j.id
                       AND earlier.actor=e.actor AND earlier.action='review' AND earlier.revision<e.revision
                       AND coalesce(earlier.subject,:uid)=:uid))
                 OR (e.action='confirm' AND (NOT j.from_response OR :uid NOT IN (j.initiator,j.partner))
                     AND j.state IN ('active','completed')))
    """


def _cards(db, user, tab, offset, project_id=None):
    staff=tab=="moderate"
    _check(not staff or allowed(user.role,"projects"),403,"forbidden")
    team=teams(db)
    joined="me.participation='joined'" if team else "me.user_id IS NOT NULL"
    incoming="j.partner=:uid AND j.state='invited'"
    waiting="false"
    details="false"
    if team:
        waiting=f"j.state='active' AND me.participation='invited' AND {_consented('j','me')}"
        details="me.participation IS NOT DISTINCT FROM 'invited'"
    condition={
        "incoming":f"({incoming}) OR ({waiting})",
        "outgoing":"j.initiator=:uid AND j.state='invited'",
        "active":"j.state='active'",
        "completed":"j.state='completed' AND NOT me.archived",
        "archive":"j.state IN ('cancelled','declined','withdrawn') OR (me.archived AND j.state='completed')",
        "disputed":"j.state='disputed'",
        "moderate":"j.state='disputed' AND me.user_id IS NULL",
    }[tab]
    scope="true" if staff else f"({joined}) OR ({waiting})" if tab=="incoming" else joined
    if project_id:
        _check(not staff,403,"forbidden")
        condition="j.id=:project_id"
        scope=f"({joined}) OR ({waiting})"
    private=f"NOT :staff AND NOT ({details})"
    # Pending participants receive the leader, their proposed role and the project brief only.
    # A moderator never receives private reviews, contact links or financial terms.
    members=""
    participants="true"
    if team:
        participants="""(m.participation='joined' OR (NOT :staff AND m.participation='invited'))
                         AND (me.participation IS DISTINCT FROM 'invited' OR m.user_id IN (:uid,j.initiator))"""
        members=f""",
            'key',m.member_key,'pending',m.participation='invited',
            'helps',CASE WHEN {private} THEN (SELECT r.member_key FROM {M} r
                      WHERE r.project_id=j.id AND r.user_id=m.helps) END,
            'allowed',m.participation='invited' AND EXISTS (SELECT FROM {E} e
                WHERE e.project_id=j.id AND e.actor=:uid AND e.subject=m.user_id AND e.action='allow'),
            'ready',m.participation='invited' AND {_consented('j','m')},
            'credited',CASE WHEN {private} THEN EXISTS (SELECT FROM {LEDGER} r
                WHERE r.beneficiary_id=m.user_id AND r.kind='confirmed_collaboration'
                AND r.source_id=CASE WHEN j.from_response AND m.user_id=j.partner
                                 THEN j.post_id::text ELSE j.id::text END) END,
            'to_me',CASE WHEN {private} THEN (SELECT r.body FROM {R} r WHERE r.project_id=j.id
                    AND r.author=m.user_id AND r.recipient=:uid) END,
            'from_me',CASE WHEN {private} THEN (SELECT r.body FROM {R} r WHERE r.project_id=j.id
                    AND r.recipient=m.user_id AND r.author=:uid) END"""
    cards = db.execute(text(f"""
        WITH visible AS ({listeners._visible(db,for_authors=True)})
        SELECT j.id,j.revision,j.title,j.state,j.created_at,j.started_at,j.finished_at,
            CASE WHEN NOT ({details}) THEN j.result END AS result,
            CASE WHEN NOT :staff THEN j.task END AS task,CASE WHEN {private} THEN j.terms END AS terms,
            CASE WHEN NOT :staff THEN j.deadline END AS deadline,me.archived,
            CASE WHEN {private} AND {Asset.format(key='j.track_id',origin='')} THEN j.track_id END AS track_id,
            CASE WHEN {private} AND p.state<>'hidden' AND p.visibility='members' THEN p.title END AS post_title,
            CASE WHEN {private} AND {portfolio.visible(db)} THEN w.title END AS work_title,
            CASE WHEN NOT ({details}) THEN (SELECT e.note FROM {E} e WHERE e.project_id=j.id AND e.action='dispute'
             ORDER BY e.revision DESC LIMIT 1) END AS reason,
            CASE WHEN NOT ({details}) THEN (SELECT e.note FROM {E} e WHERE e.project_id=j.id AND e.action='resolve'
             ORDER BY e.revision DESC LIMIT 1) END AS resolution,
            EXISTS(SELECT FROM {LEDGER} r WHERE r.beneficiary_id=j.partner AND r.kind='confirmed_collaboration'
                   AND r.source_id=CASE WHEN j.from_response THEN j.post_id::text ELSE j.id::text END) AS credited,
            (SELECT jsonb_agg(jsonb_build_object(
                'name',coalesce(a.name,'Участник'),
                'mine',m.user_id=:uid,'leader',m.user_id=j.initiator,'role',m.role,
                'contribution',CASE WHEN NOT ({details}) THEN m.contribution END,
                'approved_at',CASE WHEN NOT ({details}) THEN m.approved_at END,
                'publish',m.publish,
                'review',CASE WHEN {private} AND :uid IN (j.initiator,j.partner) THEN m.review END,
                'username',CASE WHEN {private} THEN a.username END,
                'handle',CASE WHEN {private} THEN a.id END
                {members}
            ) ORDER BY (m.user_id=j.initiator) DESC,(m.user_id=j.partner) DESC,m.user_id)
             FROM {M} m LEFT JOIN visible a ON a.author_id=m.user_id
             WHERE m.project_id=j.id AND {participants}) AS members
        FROM {J} j LEFT JOIN {M} me ON me.project_id=j.id AND me.user_id=:uid
        LEFT JOIN zrd_extensions.portfolio_works w ON w.id=j.work_id
        LEFT JOIN zrd_extensions.community_posts p ON p.id=j.post_id
        WHERE ({scope}) AND ({condition})
        ORDER BY j.created_at DESC,j.id LIMIT :limit OFFSET :offset
    """),dict(uid=user.id,staff=staff,project_id=project_id,limit=LIMIT+1,offset=offset)).mappings().all()
    return {"items":cards[:LIMIT],"next":offset+LIMIT if len(cards)>LIMIT else None,"teams":team}


def public_history_rows(db):
    """Directory search and public profile share the same consent and visibility checks."""
    # Neither terms, contributions, contact details, reviews nor the partner's identity are public.
    active="AND b.participation='joined'" if teams(db) else ""
    return f"""
        SELECT a.id AS handle,j.id,j.title,m.role,j.finished_at FROM visible a JOIN {M} m ON m.user_id=a.author_id
        JOIN {J} j ON j.id=m.project_id
        WHERE j.state='completed' AND m.publish AND m.approved_at IS NOT NULL
          AND {listeners.current_label("m.role")}
          AND (SELECT count(*)>=2 AND bool_and(b.publish AND b.approved_at IS NOT NULL AND who.id IS NOT NULL)
               FROM {M} b LEFT JOIN visible who ON who.author_id=b.user_id WHERE b.project_id=j.id {active})
          AND (j.post_id IS NULL OR EXISTS (SELECT FROM zrd_extensions.community_posts p
              WHERE p.id=j.post_id AND p.visibility='members' AND p.state<>'hidden'))
          AND (j.work_id IS NULL OR EXISTS (SELECT FROM zrd_extensions.portfolio_works w
              WHERE w.id=j.work_id AND {portfolio.visible(db)}))
          AND (j.track_id IS NULL OR {Asset.format(key='j.track_id',origin='')})
    """


def _history(db, user, target, offset):
    rows = db.execute(text(f"""
        WITH visible AS ({listeners._visible(db,for_authors=True)})
        SELECT title,role,finished_at FROM ({public_history_rows(db)}) jobs WHERE handle=:handle
        ORDER BY finished_at DESC,id LIMIT :limit OFFSET :offset
    """),dict(uid=user.id,handle=target,limit=LIMIT+1,offset=offset)).mappings().all()
    return {"items":rows[:LIMIT],"next":offset+LIMIT if len(rows)>LIMIT else None}


def _source(row, peer):
    return str(row.post_id if row.from_response and peer==row.partner else row.id)


def credit(db, row, user, request, member=None):
    """Each contribution is awarded once. Free help never creates a second source."""
    _check(row.initiator==user.id,403,"forbidden")
    _check(row.state=="completed",409,"reputation_unconfirmed")
    community.acquire_writer(db,user.id)
    _valid_session(db,user)
    peer=_selected(db,row,member) if member else row.partner
    _check(peer!=user.id,403,"forbidden")
    params=dict(pid=row.id,actor=user.id,peer=peer,source=_source(row,peer))
    _check(db.scalar(text(f"""
        SELECT count(*)>=2 AND bool_and(approved_at IS NOT NULL AND contribution<>'') FROM {M}
        WHERE project_id=:pid {"AND participation='joined'" if teams(db) else ""}
    """),params),409,"reputation_unconfirmed")
    if db.scalar(text(f"""
        SELECT true FROM {LEDGER} WHERE actor_id=:actor AND beneficiary_id=:peer
        AND source_id=:source AND kind='confirmed_collaboration'
    """),params):
        return
    # Rate-limit the same pair in either direction. A second request, an appeal or a second entry
    # referring to the same work never creates another eligible source for this beneficiary.
    pair=sorted((str(user.id),str(peer)))
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:pair,432700))"), {"pair":"-".join(pair)})
    _check(not db.scalar(text(f"""
        SELECT true FROM {LEDGER} r LEFT JOIN {J} x ON
            (x.id::text=r.source_id OR (x.from_response AND x.post_id::text=r.source_id AND x.partner=r.beneficiary_id))
            JOIN {J} now_project ON now_project.id=:pid
        WHERE r.kind='confirmed_collaboration' AND r.beneficiary_id=:peer AND (
                x.work_id=now_project.work_id OR x.track_id=now_project.track_id OR x.post_id=now_project.post_id
                OR (lower(x.title)=lower(now_project.title) AND lower(x.result)=lower(now_project.result))
        )
    """),params),409,"project_duplicate")
    settings=current(db).settings
    _check(not db.scalar(text(f"""
        SELECT count(*)>=:lim FROM {LEDGER} r
        WHERE r.kind='confirmed_collaboration' AND r.created_at>now()-interval '24 hours'
            AND ((r.actor_id=:actor AND r.beneficiary_id=:peer) OR (r.actor_id=:peer AND r.beneficiary_id=:actor))
    """),{**params,"lim":community_limit(settings,"daily_pair_credits")}),429,"slow_down")
    limit=community_limit(settings,"daily_responses")
    _check(not db.scalar(text(f"""
        SELECT count(*)>=:lim FROM {LEDGER} WHERE actor_id=:actor AND kind='confirmed_collaboration'
        AND created_at>now()-interval '24 hours'
    """),{**params,"lim":limit}),429,"slow_down")
    event=_award(db,kind="confirmed_collaboration",source=params["source"],beneficiary=peer,
                 user=user,evidence="completed")
    if event is not None:
        audit(db,request,user,"reputation.confirmed",event.id,{"kind":"confirmed_collaboration",
              "points":event.points,"evidence":"completed","project":str(row.id)})


def _change(db, user, pid, data, request):
    args=dict(uid=user.id,pid=pid)
    row=db.execute(text(f"SELECT * FROM {J} WHERE id=:pid FOR UPDATE"),args).first()
    action=data.action
    team=teams(db)
    staff=action=="resolve"
    _check(row is not None,404,"not_found")
    mine=db.execute(text(f"SELECT * FROM {M} WHERE project_id=:pid AND user_id=:uid"),args).first()
    if staff:
        _check(allowed(user.role,"projects") and row.state=="disputed",404,"not_found")
        _check(mine is None,403,"forbidden")
    else:
        _check(mine,404,"not_found")
        expected="invited" if action in ("join","refuse") else "joined"
        _check(getattr(mine,"participation","joined")==expected,404,"not_found")
    _valid_session(db,user)
    _check(data.revision==row.revision,409,"stale_revision")
    args.update(action=action,revision=data.revision+1,subject=None,
                note=data.note if action in ("dispute","resolve") else "")
    state=row.state
    leader=row.initiator==user.id
    membership=action in ("invite","join","refuse","revoke","allow")
    if membership or data.member or data.helps:
        _check(team,503,"community_unavailable")
    if membership:
        args["subject"]=_membership(db,row,user,data,args)
    elif action in ("accept","decline","withdraw"):
        _check(state=="invited")
        _check(leader==(action=="withdraw"),403,"forbidden")
        state={"accept":"active","decline":"declined","withdraw":"withdrawn"}[action]
    elif action=="edit":
        _check(state=="active")
        _check(data.role and data.contribution and data.terms,422,"invalid_body")
        helper=_selected(db,row,data.helps) if data.helps else None
        _check(helper!=user.id,422,"invalid_body")
        db.execute(text(f"""
            UPDATE {M} SET role=:role,contribution=:input {",helps=:helper" if team else ""}
            WHERE user_id=:uid AND project_id=:pid
        """),{**args,"role":data.role,"input":data.contribution,"helper":helper})
        db.execute(text(f"UPDATE {J} SET terms=:terms,deadline=:deadline,result=:result WHERE id=:pid"),
                   {**args,"terms":data.terms,"deadline":data.deadline,"result":data.result})
    elif action=="confirm":
        scope=" AND participation='joined'" if team else ""
        _check(state=="active" and row.result and db.scalar(text(f"""
            SELECT count(*)>=2 AND bool_and(contribution<>'' AND role<>'') FROM {M}
            WHERE project_id=:pid {scope}
        """),args))
        if team:
            _check(not db.scalar(text(f"""
                SELECT true FROM {M} WHERE project_id=:pid AND participation='invited'
            """),args),409,"pending_teammate")
        _check(db.execute(text(f"""UPDATE {M} SET approved_at=clock_timestamp() WHERE project_id=:pid
            AND user_id=:uid AND approved_at IS NULL"""),args).rowcount==1)
        if db.scalar(text(f"SELECT bool_and(approved_at IS NOT NULL) FROM {M} WHERE project_id=:pid {scope}"),args):
            state="completed"
    elif action=="review":
        _check(state=="completed")
        _check(data.note,422,"invalid_body")
        group=team and db.scalar(text(f"""
            SELECT count(*)>2 FROM {M} WHERE participation='joined' AND project_id=:pid
        """),args)
        if group:
            _check(data.member,422,"invalid_body")
            peer=_selected(db,row,data.member)
            _check(peer!=user.id,403,"forbidden")
            args["subject"]=peer
            db.execute(text(f"""
                INSERT INTO {R}(project_id,author,recipient,body,revision)
                VALUES(:pid,:uid,:subject,:review,:revision)
                ON CONFLICT(project_id,author,recipient) DO UPDATE SET body=excluded.body,revision=excluded.revision
            """),{**args,"review":data.note})
        else:
            _check(user.id in (row.initiator,row.partner),422,"invalid_body")
            if team:
                args["subject"]=row.partner if leader else row.initiator
                if data.member:
                    _check(_selected(db,row,data.member)==args["subject"],403,"forbidden")
            db.execute(text(f"UPDATE {M} SET review=:review WHERE project_id=:pid AND user_id=:uid"),
                       {**args,"review":data.note})
    elif action in ("archive","restore","publish","hide"):
        _check(state=="completed")
        column="archived" if action in ("archive","restore") else "publish"
        db.execute(text(f"UPDATE {M} SET {column}=:yes WHERE project_id=:pid AND user_id=:uid"),
                   {**args,"yes":action in ("archive","publish")})
    elif action=="credit":
        credit(db,row,user,request,data.member)
        args["subject"]=_selected(db,row,data.member) if data.member else row.partner
    elif action=="dispute":
        _check(state in ("active","completed"))
        _check(data.note,422,"invalid_body")
        state="disputed"
    elif action=="resolve":
        _check(data.note and data.decision,422,"invalid_body")
        state="active" if data.decision=="resume" else "cancelled"
        audit(db,request,user,"collaboration.resolved",pid,{"decision":data.decision})
    if action in ("edit","resolve","dispute","join"):
        db.execute(text(f"UPDATE {M} SET approved_at=NULL,publish=false,archived=false WHERE project_id=:pid"),args)
    db.execute(text(f"""
        UPDATE {J} SET state=:state,revision=:revision,
            started_at=CASE WHEN :action='accept' THEN clock_timestamp() ELSE started_at END,
            finished_at=CASE WHEN :state='completed' THEN coalesce(finished_at,clock_timestamp()) END
        WHERE id=:pid
    """),{**args,"state":state})
    if row.from_response and state!=row.state and state in ("completed","cancelled"):
        db.execute(text("""
            UPDATE zrd_extensions.community_responses SET state=:state
            WHERE post_id=:post AND applicant_id=:peer AND state IN ('accepted','completed') AND state<>:state
        """),dict(state="completed" if state=="completed" else "withdrawn",post=row.post_id,peer=row.partner))
    db.execute(text(f"""
        INSERT INTO {E}(project_id,actor,action,note,revision{",subject" if team else ""})
        VALUES(:pid,:uid,:action,:note,:revision{",:subject" if team else ""})
    """),args)
    return {"state":state,"revision":args["revision"]}


def attach(api,connection,session):
    def member(response: Response,user=Depends(session),db=Depends(connection)):
        response.headers["Cache-Control"]="private, no-store"
        _check(user.city_id and allowed(user.role,"participate"),403,"city_required")
        _check(installed(db),503,"community_unavailable")
        return user

    @api.post("/projects")
    def invite(data:Invitation,user=Depends(member),db=Depends(connection)):
        return _invite(db,user,data)

    @api.get("/projects")
    def cards(tab:Tab="incoming",offset:int=Query(0,ge=0,le=1_000_000),project_id:UUID|None=None,
              user=Depends(member),db=Depends(connection)):
        return _cards(db,user,tab,offset,project_id)

    @api.get("/projects/public/{target}")
    def history(target:str,offset:int=Query(0,ge=0,le=1_000_000),user=Depends(member),db=Depends(connection)):
        _check(len(target) in (36,64),404,"not_found")
        return _history(db,user,target,offset)

    @api.patch("/projects/{pid}")
    def change(pid:UUID,data:Change,request:Request,user=Depends(member),db=Depends(connection)):
        return _change(db,user,pid,data,request)

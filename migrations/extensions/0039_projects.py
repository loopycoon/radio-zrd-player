"""Private structured collaborations. Keep the old post and response records intact."""
from alembic import op

revision = "projects39"
down_revision = "works38"


def _credits(eligibility):
    op.execute(f"""
        CREATE OR REPLACE VIEW zrd_extensions.effective_reputation WITH (security_invoker=true) AS
            SELECT e.* FROM zrd_extensions.reputation_events e
            WHERE NOT EXISTS (
                SELECT FROM zrd_extensions.reputation_corrections c
                WHERE c.beneficiary_id=e.beneficiary_id AND c.source_id=e.source_id
            ) {eligibility};
    """)


def upgrade():
    op.execute("""
        ALTER TABLE zrd_extensions.listener_profiles ADD COLUMN availability text
            CHECK (availability IN ('open','paid','exchange','joint','busy','closed','unset'));
        GRANT UPDATE(availability) ON zrd_extensions.listener_profiles TO zrd_runtime;

        CREATE TABLE zrd_extensions.collaboration_projects (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            initiator uuid NOT NULL, partner uuid NOT NULL CHECK (initiator<>partner),
            request_id uuid NOT NULL, fingerprint bytea NOT NULL,
            post_id uuid REFERENCES zrd_extensions.community_posts(id),
            from_response boolean NOT NULL DEFAULT false CHECK (NOT from_response OR post_id IS NOT NULL),
            track_id uuid, work_id uuid REFERENCES zrd_extensions.portfolio_works(id),
            title text NOT NULL, task text NOT NULL, terms text NOT NULL, deadline date,
            result text NOT NULL DEFAULT '',
            state text NOT NULL CHECK(state IN ('invited','active','declined','withdrawn','completed','disputed','cancelled')),
            revision bigint NOT NULL DEFAULT 1, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            started_at timestamptz, finished_at timestamptz,
            UNIQUE(initiator,request_id)
        );
        CREATE UNIQUE INDEX collaboration_response ON zrd_extensions.collaboration_projects(post_id,partner)
            WHERE from_response;
        CREATE INDEX collaboration_inbox ON zrd_extensions.collaboration_projects(partner,created_at DESC);
        CREATE INDEX collaboration_sent ON zrd_extensions.collaboration_projects(initiator,created_at DESC);
        CREATE INDEX collaboration_disputes ON zrd_extensions.collaboration_projects(created_at) WHERE state='disputed';
        CREATE TABLE zrd_extensions.collaboration_members (
            project_id uuid NOT NULL REFERENCES zrd_extensions.collaboration_projects(id),
            user_id uuid NOT NULL, role text NOT NULL, contribution text NOT NULL DEFAULT '',
            approved_at timestamptz, review text NOT NULL DEFAULT '',
            publish boolean NOT NULL DEFAULT false, archived boolean NOT NULL DEFAULT false,
            PRIMARY KEY(project_id,user_id)
        );
        CREATE TABLE zrd_extensions.collaboration_events (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            project_id uuid NOT NULL REFERENCES zrd_extensions.collaboration_projects(id),
            actor uuid NOT NULL, action text NOT NULL, note text NOT NULL DEFAULT '',
            revision bigint NOT NULL, stamp timestamptz NOT NULL DEFAULT clock_timestamp(),
            UNIQUE(project_id,revision)
        );
        GRANT SELECT,INSERT,UPDATE(state,revision,started_at,finished_at,terms,deadline,result)
            ON zrd_extensions.collaboration_projects TO zrd_runtime;
        GRANT SELECT,INSERT,UPDATE(role,contribution,approved_at,review,publish,archived)
            ON zrd_extensions.collaboration_members TO zrd_runtime;
        GRANT SELECT,INSERT ON zrd_extensions.collaboration_events TO zrd_runtime;

        -- Build a new workspace only for open accepted partnerships. Never copy a private response
        -- or infer consent, credit, a start date or completion from a message.
        WITH imported AS (
            INSERT INTO zrd_extensions.collaboration_projects(
                initiator,partner,request_id,fingerprint,post_id,from_response,title,task,terms,state,started_at
            )
            SELECT p.author_id,r.applicant_id,gen_random_uuid(),''::bytea,p.id,true,p.title,p.body,
                CASE p.compensation WHEN 'paid' THEN 'Платно' WHEN 'creative' THEN 'Творчество'
                    WHEN 'barter' THEN 'Бартер' ELSE 'По договорённости' END,'active',e.happened_at
            FROM zrd_extensions.community_posts p JOIN zrd_extensions.community_responses r ON r.post_id=p.id
            LEFT JOIN zrd_extensions.community_response_events e ON e.post_id=p.id
                AND e.applicant_id=r.applicant_id AND e.state='accepted'
            WHERE r.state='accepted' AND p.kind='collaboration' AND p.visibility='members'
                AND p.state<>'hidden' AND p.author_id<>r.applicant_id
            RETURNING id,initiator,partner
        )
        INSERT INTO zrd_extensions.collaboration_members(project_id,user_id,role)
        SELECT id,initiator,'Автор объявления' FROM imported
        UNION ALL SELECT id,partner,'Участник' FROM imported;
    """)
    _credits("""
        AND (e.kind<>'confirmed_collaboration' OR NOT EXISTS (
            SELECT FROM zrd_extensions.collaboration_projects j
            WHERE j.state<>'completed' AND (
                j.id::text=e.source_id OR
                (j.from_response AND j.partner=e.beneficiary_id AND j.post_id::text=e.source_id)
            )
        ))
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS(SELECT FROM zrd_extensions.collaboration_projects)
                OR EXISTS(SELECT FROM zrd_extensions.listener_profiles WHERE availability IS NOT NULL)
            THEN RAISE EXCEPTION 'retain collaboration records and availability'; END IF;
        END $$;
    """)
    _credits("")
    op.execute("""
        DROP TABLE zrd_extensions.collaboration_events,zrd_extensions.collaboration_members,
            zrd_extensions.collaboration_projects;
        ALTER TABLE zrd_extensions.listener_profiles DROP COLUMN availability;
    """)

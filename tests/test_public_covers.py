"""Charts and listening history must reference the same already approved image."""

from uuid import uuid4

import pytest
from sqlalchemy import text

from services.worker.artwork import standard
from tests.fixtures import OWNER_ID
from tests.test_api import URL, login
from tests.test_charts import air, event, identity
from tests.test_live_uploads import AUTHOR, _draft, _review, _submit, live, mp3  # noqa: F401
from tests.test_studio import image, meta, studio  # noqa: F401


@pytest.mark.parametrize("custom", [False, True])
def test_published_cover_in_chart_reviews_and_history(studio, engine, mp3, custom):  # noqa: F811
    api = studio.api
    author, observer = login(api, AUTHOR), login(api, OWNER_ID)
    cover = image(api, author, "cover", standard().main) if custom else "standard"
    upload = _draft(api, author, details=meta(cover=cover))
    version = _submit(api, author, upload, mp3[0]).json()["track_version_id"]
    assert _review(api, observer, upload).is_success
    with engine.begin() as db:
        now = db.scalar(text("SELECT now()"))
        airing = air(db, version, now)
        voters = db.scalars(text("INSERT INTO users(telegram_id) SELECT generate_series(7520,7529) RETURNING id")).all()
        for i, voter in enumerate(voters):
            event(db, voter, version, airing, now, comment="Тестовый отзыв к записи" if not i else None)
        db.execute(text("""
            INSERT INTO zrd_extensions.listens(event_id,user_id,version_id)
            VALUES(:event,:listener,:version)
        """), {"event": uuid4(), "listener": identity(db, OWNER_ID), "version": version})

    def public_covers():
        charts = api.get(URL + "/charts", headers=observer).json()["items"]
        comments = api.get(URL + "/charts/reviews", headers=observer).json()["items"]
        heard = api.get(URL + "/radio/preferences", headers=observer).json()["history"]
        return [row["cover"] for row in charts + comments + heard]

    assert public_covers() == [cover, cover, cover]
    with engine.begin() as db:
        db.execute(text("UPDATE tracks SET visible=false WHERE owner_id=:uid"), {"uid": identity(db, AUTHOR)})
    assert not public_covers()
    private, = api.get(URL + "/charts/reviews?scope=received", headers=author).json()["items"]
    assert private["cover"] is None

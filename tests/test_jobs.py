"""Only the scheduler, which sends JOBS_SECRET, can run the jobs at /jobs/<name>."""

import pytest

from oh_queue.models import Group, GroupStatus, db

JOB = "/jobs/clear_inactive_groups"


def add_group(app):
    """A group nobody has open, which the job ends."""
    with app.app_context():
        group = Group(question="1", description="", assignment_id=1, location_id=1, course="cs61a",
                      group_status=GroupStatus.active)
        db.session.add(group)
        db.session.commit()
        return group.id


def status(app, group_id):
    with app.app_context():
        return db.session.get(Group, group_id).group_status


def test_the_job_runs_with_the_secret(app, client, jobs_secret):
    group_id = add_group(app)
    assert client.post(JOB, headers=jobs_secret).status_code == 200
    assert status(app, group_id) == GroupStatus.resolved


@pytest.mark.parametrize("headers", [
    {},
    {"Authorization": "Bearer wrong"},
    {"Authorization": "Bearer jobs-secre"},
    {"Authorization": "Basic jobs-secret"},
    {"Authorization": "jobs-secret"},
])
def test_the_job_is_refused_without_the_secret(app, client, jobs_secret, headers):
    group_id = add_group(app)
    response = client.post(JOB, headers=headers)
    assert response.status_code == 401
    assert "Send the jobs secret" in response.get_data(as_text=True)
    assert status(app, group_id) == GroupStatus.active


def test_no_job_runs_without_a_jobs_secret(app, client):
    group_id = add_group(app)
    # Not even with an empty secret.
    for headers in [{}, {"Authorization": "Bearer "}]:
        response = client.post(JOB, headers=headers)
        assert response.status_code == 403
        assert "Jobs are turned off" in response.get_data(as_text=True)
    assert status(app, group_id) == GroupStatus.active

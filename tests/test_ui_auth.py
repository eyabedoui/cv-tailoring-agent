"""Tests for the environment-based chat login."""

from ui.auth import check_credentials

ENV = {"CHAT_USERNAME": "nouha", "CHAT_PASSWORD": "s3cret"}


def test_correct_login_accepted():
    assert check_credentials("nouha", "s3cret", env=ENV)


def test_wrong_password_refused():
    assert not check_credentials("nouha", "nope", env=ENV)


def test_wrong_username_refused():
    assert not check_credentials("other", "s3cret", env=ENV)


def test_missing_password_env_refuses_everyone():
    assert not check_credentials("candidate", "", env={})
    assert not check_credentials("candidate", "anything", env={"CHAT_USERNAME": "candidate"})


def test_empty_password_never_matches_empty_config():
    assert not check_credentials("nouha", "", env={"CHAT_USERNAME": "nouha", "CHAT_PASSWORD": ""})

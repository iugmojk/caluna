import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from caluna.sources.icloud import ICloudCalDAVClient


def feed(uid='new', summary='Course'):
    return (f'BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:{uid}\r\n'
            f'DTSTART:20260921T080000Z\r\nDTEND:20260921T100000Z\r\nSUMMARY:{summary}\r\n'
            'END:VEVENT\r\nEND:VCALENDAR\r\n').encode()


def source():
    client = ICloudCalDAVClient(SimpleNamespace(config=SimpleNamespace(subscribed_calendars=['EDT Fac'])))
    client._subscriptions = {'fac': 'https://example.test/private-feed'}
    return client


def response(data):
    result = MagicMock()
    result.__enter__.return_value.read.return_value = data
    return result


def test_feed_updates_and_deletions():
    client = source()
    with patch('caluna.sources.icloud.urlopen', return_value=response(feed())) as get:
        result = client._subscription_changes('fac', json.dumps({'uids': ['removed']}))
    assert result.deleted_uids == ['removed']
    assert result.modified[0].summary == 'Course'
    get.assert_called_once_with('https://example.test/private-feed', timeout=60)
    with patch('caluna.sources.icloud.urlopen', return_value=response(feed(summary='Moved'))):
        updated = client._subscription_changes('fac', result.new_sync_token)
    assert not updated.deleted_uids
    assert updated.modified[0].summary == 'Moved'


@pytest.mark.parametrize('data', [b'Bad gateway', b'BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:x\r\nEND:VEVENT\r\nEND:VCALENDAR'])
def test_invalid_feed_fails_without_deletions(data):
    with patch('caluna.sources.icloud.urlopen', return_value=response(data)):
        with pytest.raises(RuntimeError, match='state preserved'):
            source()._subscription_changes('fac', json.dumps({'uids': ['keep']}))


def test_network_failure_does_not_expose_url():
    with patch('caluna.sources.icloud.urlopen', side_effect=ValueError('https://secret.test/token')):
        with pytest.raises(RuntimeError) as exc:
            source()._subscription_changes('fac', None)
    assert 'secret' not in str(exc.value)


def test_discovery_selects_enabled_subscriptions():
    client = source()
    client.client = MagicMock()
    client.principal = MagicMock()
    client.client.propfind.return_value._raw = b'''<d:multistatus xmlns:d="DAV:" xmlns:cs="http://calendarserver.org/ns/">
    <d:response><d:href>/cal/fac/</d:href><d:propstat><d:status>HTTP/1.1 200 OK</d:status><d:prop>
    <d:displayname>EDT Fac</d:displayname><d:resourcetype><cs:subscribed/></d:resourcetype>
    <cs:source><d:href>webcal://example.test/feed</d:href></cs:source></d:prop></d:propstat></d:response>
    <d:response><d:href>/cal/other/</d:href><d:propstat><d:status>HTTP/1.1 200 OK</d:status><d:prop>
    <d:displayname>Other</d:displayname><d:resourcetype><cs:subscribed/></d:resourcetype>
    <cs:source><d:href>https://example.test/other</d:href></cs:source></d:prop></d:propstat></d:response>
    </d:multistatus>'''
    calendars = client._list_subscriptions()
    assert [(c.calendar_id, c.display_name) for c in calendars] == [('fac', 'EDT Fac')]
    assert client._subscriptions == {'fac': 'https://example.test/feed'}

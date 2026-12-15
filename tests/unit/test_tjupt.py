from __future__ import annotations

import json

import pytest
from PIL import Image
from requests import Response

from ptsites.base.entry import SignInEntry
from ptsites.trackers.tjupt import MainClass, compareHash, toHash


def _json_response(url: str, payload: dict, status_code: int = 200) -> Response:
    response = Response()
    response.status_code = status_code
    response.url = url
    response._content = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    return response


def test_to_hash_uses_grayscale_average_threshold() -> None:
    image = Image.new('L', (10, 10))
    image.putdata([0] * 50 + [255] * 50)

    assert toHash(image) == '0' * 50 + '1' * 50


def test_compare_hash_returns_matching_pixel_ratio() -> None:
    assert compareHash('0' * 50 + '1' * 50, '0' * 75 + '1' * 25) == 0.75


def test_sign_in_workflow_uses_legacy_usercp_entry() -> None:
    tracker = MainClass()
    entry = SignInEntry()
    workflow = tracker.sign_in_build_workflow(entry, {})

    assert workflow[0].url == '/usercp.php'
    assert workflow[0].is_base_content is True
    assert entry['extra_msg'] == '未签到: https://tjupt.org/attendance.php'


@pytest.mark.parametrize(('counts', 'seeding', 'leeching'), [
    ('种子数合计 123 / 4', '123', '4'),
    ('种子数合计 0 / 0', '0', '0'),
    ('当前做种 [显示/隐藏] 加载中... 当前下载 [显示/隐藏] 加载中...', '*', '*'),
])
def test_details_support_legacy_and_async_counts(monkeypatch, counts, seeding, leeching) -> None:
    tracker = MainClass()
    entry = SignInEntry()
    entry.update({
        'site_name': 'tjupt',
        'site_config': 'test-cookie',
        'url': tracker.URL,
        'base_content': '<a href="userdetails.php?id=123">User</a>',
    })
    response = Response()
    response.status_code = 200
    response.url = tracker.URL + 'userdetails.php?id=123'
    response._content = f'''
        <table id="info_block"><tr><td>魔力值 [使用|茉莉园]: 1,399,242.9</td></tr></table>
        <div id="outer"><table class="main"><tr><td>
        清除冗余种子（有可能造成一段时间内上传量和魔力值无法计算，请谨慎使用。）
        邀请 1
        加入日期2021-03-17 01:59:41
        上传量5.244 TiB
        H&amp;R积分100
        {counts}
        完成种子 加载中... 未完成种子 加载中...
        </td></tr></table></div>
    '''.encode('utf-8')
    monkeypatch.setattr(tracker, 'request', lambda *args, **kwargs: response)

    tracker.get_details(entry, {})

    assert not entry.failed
    assert entry['details'] == {
        'uploaded': '5.244 TiB', 'downloaded': '*', 'share_ratio': '*',
        'points': '1399242.9', 'join_date': '2021-03-17',
        'seeding': seeding, 'leeching': leeching, 'hr': '0',
    }


def test_missing_required_detail_still_fails_to_parse() -> None:
    tracker = MainClass()
    assert tracker.get_detail_value('加载中...', tracker.details_selector['details']['uploaded']) is None
    assert tracker.get_detail_value('', None) == '*'


def test_get_messages_reads_v2_api_and_filters_ignored(monkeypatch) -> None:
    tracker = MainClass()
    entry = SignInEntry()
    entry.update({
        'site_name': 'tjupt',
        'url': tracker.URL,
        'messages': '',
        'prefix': 'Messages',
    })

    calls = []

    def fake_request(_entry, method, url, **kwargs):
        calls.append((method, url, kwargs.get('headers')))
        if url == 'https://tjupt.org/api/v2/messages?box=1&read=unread':
            return _json_response(url, {
                'data': [
                    {'id': 101, 'subject': '您正在下载或做种的种子被删除', 'unread': True, 'excerpt': 'deleted'},
                    {'id': 102, 'subject': '重要通知', 'unread': True, 'excerpt': 'short'},
                    {'id': 103, 'subject': '已读消息', 'unread': False, 'excerpt': 'old'},
                ],
                'meta': {'page': 1, 'per_page': 25, 'total': 3},
            })
        if url == 'https://tjupt.org/api/v2/messages/101':
            return _json_response(url, {'data': {'id': 101, 'body': 'deleted body'}})
        if url == 'https://tjupt.org/api/v2/messages/102':
            return _json_response(url, {'data': {'id': 102, 'body': '完整正文内容'}})
        raise AssertionError(f'Unexpected URL: {url}')

    monkeypatch.setattr(tracker, 'request', fake_request)

    tracker.get_messages(entry, {})

    assert not entry.failed
    assert calls[0] == ('get', 'https://tjupt.org/api/v2/messages?box=1&read=unread', {'X-TJUPT-Request': '1'})
    assert 'Title: 重要通知' in entry['messages']
    assert 'Link: https://tjupt.org/v2/messages/102' in entry['messages']
    assert '完整正文内容' in entry['messages']
    assert '您正在下载或做种的种子被删除' not in entry['messages']
    assert '已读消息' not in entry['messages']


def test_get_messages_handles_empty_unread_list(monkeypatch) -> None:
    tracker = MainClass()
    entry = SignInEntry()
    entry.update({
        'site_name': 'tjupt',
        'url': tracker.URL,
        'messages': '',
        'prefix': 'Messages',
    })
    monkeypatch.setattr(
        tracker,
        'request',
        lambda _entry, _method, url, **kwargs: _json_response(url, {'data': [], 'meta': {'total': 0}}),
    )

    tracker.get_messages(entry, {})

    assert not entry.failed
    assert entry['messages'] == ''

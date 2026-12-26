from __future__ import annotations

import pytest
from requests import Response

from ptsites.base.entry import SignInEntry
from ptsites.trackers.iptorrents import MainClass


@pytest.mark.parametrize(('stats_html', 'expected'), [
    (
        '''
        <span class="c_ratio tTipWrap"><div class="tTip ttop">Ratio</div>Ratio <b>573055.312</b></span>
        <span class="tTipWrap"><div class="tTip ttop">Uploaded</div><i class="fa fa-upload grn"></i> <b>43 GB</b></span>
        <span class="tTipWrap"><div class="tTip ttop">Downloaded</div><i class="fa fa-download red"></i> <b>78.7 KB</b></span>
        <a href="/peers?u=2027475" class="tTipWrap" aria-label="Active torrents: 12 seeding, 3 leeching">
            <div class="tTip ttop">Active Torrents: 12 seeding, 3 leeching</div>
            <i class="fa fa-angle-double-up ico grn"></i> <b>12</b>
            <i class="fa fa-angle-double-down ico red"></i> <b>3</b>
        </a>
        <a href="/mybonus.php" class="tTipWrap"><div class="tTip ttop">Bonus Points</div><b>89,527</b><span class="n-w"> points</span></a>
        ''',
        {
            'uploaded': '43 GB',
            'downloaded': '78.7 KB',
            'share_ratio': '573055.312',
            'points': '89527',
            'join_date': '2021-05-07',
            'seeding': '12',
            'leeching': '3',
            'hr': '*',
        },
    ),
    (
        '''
        <span class="c_ratio tTipWrap"><div class="tTip ttop">Ratio</div>-</span>
        <span class="tTipWrap"><div class="tTip ttop">Uploaded</div><i class="fa fa-upload grn"></i> 100 GB</span>
        <span class="tTipWrap"><div class="tTip ttop">Downloaded</div><i class="fa fa-download red"></i> 0 B</span>
        <a href="/peers?u=2027475" class="tTipWrap"><div class="tTip ttop">Active Torrents</div><i class="fa fa-upload"></i> 5 <i class="fa fa-download"></i> 1</a>
        <a href="/mybonus.php" class="tTipWrap"><div class="tTip ttop">Bonus Points</div>1,234</a>
        ''',
        {
            'uploaded': '100 GB',
            'downloaded': '0 B',
            'share_ratio': '0',
            'points': '1234',
            'join_date': '2021-05-07',
            'seeding': '5',
            'leeching': '1',
            'hr': '*',
        },
    ),
])
def test_details_support_new_and_legacy_stats_bar(monkeypatch, stats_html, expected) -> None:
    tracker = MainClass()
    entry = SignInEntry()
    entry.update({
        'site_name': 'iptorrents',
        'site_config': 'test-cookie',
        'url': tracker.URL,
        'base_content': '<a href="/u/2027475">User</a>',
    })
    response = Response()
    response.status_code = 200
    response.url = 'https://iptorrents.com/user.php?u=2027475'
    response._content = f'''
        <!DOCTYPE html><html><body>
        <div class="stats">{stats_html}</div>
        <span>Joined <time datetime="2021-05-07T08:26:06+00:00">7 May 2021</time></span>
        </body></html>
    '''.encode('utf-8')
    monkeypatch.setattr(tracker, 'request', lambda *args, **kwargs: response)

    tracker.get_details(entry, {})

    assert not entry.failed
    assert entry['details'] == expected

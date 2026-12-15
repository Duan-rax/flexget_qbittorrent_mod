import json
import re
from io import BytesIO
from pathlib import Path
from time import sleep
from typing import Final
from urllib.parse import urljoin

import requests
from flexget.utils.soup import get_soup
from loguru import logger
from PIL import Image

from ..base.entry import SignInEntry
from ..base.request import NetworkState, check_network_state
from ..base.reseed import ReseedPasskey
from ..base.sign_in import SignState, check_final_state, check_sign_in_state
from ..base.work import Work
from ..schema.nexusphp import NexusPHP
from ..utils import net_utils


class MainClass(NexusPHP, ReseedPasskey):
    URL: Final = 'https://tjupt.org/'
    BREAK_REGEX: Final = r'已断签.*?天，当前可补签天数为 <b>(\d+)</b> 天'
    IMG_SELECTOR: Final = 'table.captcha img'
    ANSWER_SELECTOR: Final = 'table.captcha form > table > tbody > tr:nth-child(2) > td'
    CONFIRM: Final = {'action': 'confirm'}
    CANCEL: Final = {'action': 'cancel'}
    IGNORE_TITLE = '您正在下载或做种的种子被删除'
    MESSAGES_API_URL: Final = '/api/v2/messages?box=1&read=unread'
    MESSAGE_DETAIL_API_URL: Final = '/api/v2/messages/{}'
    MESSAGE_LINK_URL: Final = '/v2/messages/{}'
    API_HEADERS: Final = {'X-TJUPT-Request': '1'}
    USER_CLASSES: Final = {
        'uploaded': [5368709120000, 53687091200000],
        'days': [336, 924]
    }

    def sign_in_build_workflow(self, entry: SignInEntry, config: dict) -> list[Work]:
        entry['extra_msg'] = f'未签到: {urljoin(self.URL, "/attendance.php")}'
        return [
            Work(
                # url='/attendance.php',
                url='/usercp.php',
                method=self.sign_in_by_get,
                # succeed_regex=['今日已签到'],
                succeed_regex=['欢迎'],
                assert_state=(check_sign_in_state, SignState.NO_SIGN_IN),
                is_base_content=True
            ),
            Work(
                url='/attendance.php',
                method=self.sign_in_by_douban,
                succeed_regex=['这是您的首次签到，本次签到获得.*?个魔力值。',
                               '签到成功，这是您的第.*?次签到，已连续签到.*?天，本次签到获得.*?个魔力值。',
                               '重新签到成功，本次签到获得.*?个魔力值'],
                assert_state=(check_final_state, SignState.SUCCEED)
            )
        ]

    @property
    def details_selector(self) -> dict:
        selector = super().details_selector
        net_utils.dict_merge(selector, {
            'details': {
                'uploaded': {
                    'regex': (r'(上[传傳]量|Uploaded).*?([\d.]+ ?[ZEPTGMK]?i?B)', 2)
                },
                'downloaded': None,
                'share_ratio': None,
                'seeding': {
                    'regex': '种子数合计.*?(\\d+)',
                    'optional': True,
                },
                'leeching': {
                    'regex': '种子数合计.*?\\d+\\D+(\\d+)',
                    'optional': True,
                },
                'hr': {
                    'regex': 'H&R.*?(\\d+)',
                    'handle': self.handle_hr
                }

            }
        })
        return selector

    def get_detail_value(self, content: str, detail_config: dict) -> str | None:
        value = super().get_detail_value(content, detail_config)
        # TJUPT now loads torrent counts asynchronously. Keep parsing legacy
        # pages, but use the existing unknown marker when counts are absent.
        if value is None and detail_config and detail_config.get('optional'):
            return '*'
        return value

    def sign_in_by_douban(self, entry: SignInEntry, config: dict, work: Work, last_content: str):
        if break_match := re.search(self.BREAK_REGEX, last_content):
            if int(break_match.group(1)) > 0:
                params = self.CONFIRM
            else:
                params = self.CANCEL
            response = self.request(entry, 'get', work.url, params=params)
            network_state = check_network_state(entry, response.url, response)
            if not network_state == NetworkState.SUCCEED:
                return
            last_content = net_utils.decode(response)
        captcha_el = get_soup(last_content).select_one(self.IMG_SELECTOR)
        answer_el = get_soup(last_content).select_one(self.ANSWER_SELECTOR)
        value = list(map(lambda x: x['value'], answer_el.select('input')))
        answer = get_soup(str(answer_el).replace('<br/>', '|')).text.split('|')[0:-1]

        answers = list(zip(value, answer))

        captcha_img_url = urljoin(self.URL, captcha_el['src'])

        answer = self.get_answer(entry, config, captcha_img_url, answers)
        if not answer:
            return
        data = {
            'answer': answer,
            'submit': '提交'
        }
        return self.request(entry, 'post', work.url, data=data)

    def get_answer(self, entry, config, captcha_img_url, answers):
        question_file = Path(__file__).parent.parent.joinpath(f'data/{entry["site_name"]}.json')
        if question_file.is_file():
            question_json = json.loads(question_file.read_text(encoding='utf-8'))
        else:
            question_json = {}
        img_name = captcha_img_url.split('/')[-1]
        cache_question = question_json.get(img_name)
        if cache_question:
            cache_answer = cache_question.get('answer')
            for value, answer in answers:
                if cache_answer == answer:
                    return value
            entry.fail_with_prefix('cache error!')
            return None

        captcha_img_response = self.request(entry, 'get', captcha_img_url)
        if captcha_img_response is None or captcha_img_response.status_code != 200:
            entry.fail_with_prefix('Can not get captcha_img')
            return None
        captcha_img = Image.open(BytesIO(captcha_img_response.content))
        captcha_img_hash = toHash(captcha_img)

        for value, answer in answers:
            logger.info((value, answer))
            skip = False
            for q in question_json.values():
                if q['answer'] == answer:
                    skip = True
            if skip:
                logger.info('skip')
                continue
            movies = requests.get(f'https://movie.douban.com/j/subject_suggest?q={answer}',
                                  headers={'user-agent': config.get('user-agent')}).json()
            if len(movies) == 0:
                logger.info(f'https://movie.douban.com/j/subject_suggest?q={answer} length: 0')
            for movie in movies:
                movie_img_response = requests.get(movie.get('img'))
                if movie_img_response is None or movie_img_response.status_code != 200:
                    entry.fail_with_prefix('douban error!')
                    return None
                movie_img = Image.open(BytesIO(movie_img_response.content))
                movie_img_hash = toHash(movie_img)
                score = compareHash(captcha_img_hash, movie_img_hash)
                logger.info(f'{movie.get("title")} url:{movie.get("img")} score: {score}')
                if score > 0.9:
                    question_json[img_name] = {
                        'hash': captcha_img_hash,
                        'answer': answer
                    }
                    question_file.write_text(json.dumps(question_json, indent=4, ensure_ascii=False), encoding='utf-8')
                    return value
                sleep(5)
        logger.info(f'img_name: {captcha_img_url}, answers: {answers}')
        logger.info(json.dumps({
            img_name: {
                'hash': captcha_img_hash,
                'answer': ''
            }
        }, indent=4, ensure_ascii=False))
        entry.fail_with_prefix('Cannot find answer')
        return None

    def get_messages(self, entry: SignInEntry, config: dict) -> None:
        messages_url = urljoin(entry['url'], self.MESSAGES_API_URL)
        message_box_response = self.request(entry, 'get', messages_url, headers=self.API_HEADERS)
        message_box_network_state = check_network_state(entry, messages_url, message_box_response)
        if message_box_network_state != NetworkState.SUCCEED:
            entry.fail_with_prefix(f'Can not read message box! url:{messages_url}')
            return

        try:
            payload = message_box_response.json()
            messages = payload.get('data') if isinstance(payload, dict) else None
        except ValueError:
            messages = None
        if not isinstance(messages, list):
            entry.fail_with_prefix(f'Can not parse message box! url:{messages_url}')
            return

        failed = False
        for message in messages:
            if not isinstance(message, dict) or message.get('unread') is False:
                continue
            message_id = message.get('id')
            title = str(message.get('subject') or '')
            message_link = (
                urljoin(entry['url'], self.MESSAGE_LINK_URL.format(message_id))
                if message_id is not None
                else messages_url
            )
            if message_id is not None:
                detail_url = urljoin(entry['url'], self.MESSAGE_DETAIL_API_URL.format(message_id))
                detail_response = self.request(entry, 'get', detail_url, headers=self.API_HEADERS)
                detail_network_state = check_network_state(entry, detail_url, detail_response)
                if detail_network_state != NetworkState.SUCCEED:
                    message_body = 'Can not read message body!'
                    failed = True
                else:
                    try:
                        detail_payload = detail_response.json()
                        detail_data = detail_payload.get('data') if isinstance(detail_payload, dict) else None
                    except ValueError:
                        detail_data = None
                    raw_body = detail_data.get('body') if isinstance(detail_data, dict) else None
                    if raw_body is None:
                        raw_body = message.get('excerpt')
                    message_body = str(raw_body).strip() if raw_body is not None else 'Can not find message body!'
            else:
                message_body = str(message.get('excerpt') or 'Can not find message body!').strip()

            if self.IGNORE_TITLE and re.match(self.IGNORE_TITLE, title):
                logger.info(f'\nIgnore Title: {title}\nLink: {message_link}\n{message_body}')
                continue
            entry['messages'] = entry.get('messages', '') + f'\nTitle: {title}\nLink: {message_link}\n{message_body}'
        if failed:
            entry.fail_with_prefix('Can not read message body!')

    def handle_hr(self, hr):
        return str(100 - int(hr))


def toHash(img, shape=(10, 10)):
    gray = img.resize(shape).convert('L')
    pixels = list(gray.getdata())
    avg = sum(pixels) / len(pixels)
    return ''.join('1' if pixel > avg else '0' for pixel in pixels)


def compareHash(hash1, hash2, shape=(10, 10)):
    n = 0
    if len(hash1) != len(hash2):
        return -1
    for i in range(len(hash1)):
        if hash1[i] == hash2[i]:
            n = n + 1
    return n / (shape[0] * shape[1])

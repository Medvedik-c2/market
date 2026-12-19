"""Пример запуска tele2api: авторизация по SMS (или постоянному паролю)
с кэшированием токенов и демонстрацией основных методов.

Запуск из папки проекта:

    python main.py                          # номер по умолчанию 79991234567
    python main.py 79991234567              # другой номер
    python main.py --send-code              # только запросить SMS-код
    python main.py --sms-code 123456        # войти готовым SMS-кодом
    python main.py --password 123456        # постоянный пароль вместо SMS

Токены сохраняются в .token.json (файл в .gitignore) и переиспользуются
между запусками, пока refresh-токен не истечёт.
"""

import argparse
import json
import sys
from pathlib import Path

from tele2api import Tele2Api, Tele2ApiError, Tele2AuthError

ROOT = Path(__file__).resolve().parent
TOKEN_FILE = ROOT / '.token.json'
DEFAULT_PHONE = '79991234567'


def load_tokens(phone: str):
    """Возвращает сохранённые (access_token, refresh_token) для номера."""
    if not TOKEN_FILE.exists():
        return '', ''
    try:
        data = json.loads(TOKEN_FILE.read_text(encoding='utf-8'))
    except (ValueError, OSError):
        return '', ''
    if data.get('phone') != phone:
        return '', ''
    return data.get('access_token', ''), data.get('refresh_token', '')


def save_tokens(phone: str, access_token: str, refresh_token: str) -> None:
    """Сохраняет токены в .token.json."""
    TOKEN_FILE.write_text(json.dumps({
        'phone': phone,
        'access_token': access_token,
        'refresh_token': refresh_token,
    }, ensure_ascii=False, indent=2), encoding='utf-8')


def sms_login(api: Tele2Api) -> None:
    """Полный вход по SMS-коду: запрос кода -> ввод -> authorization."""
    api.get_sms_code()
    code = input('Введите код из SMS: ').strip()
    api.authorization(code)


def build_api(phone: str, password: str = '', sms_code: str = '') -> Tele2Api:
    """Создаёт клиент и авторизуется: кэш токенов -> пароль -> SMS-код."""
    access, refresh = load_tokens(phone)
    api = Tele2Api(phone, access_token=access, refresh_token=refresh)

    if access:
        # Токен есть: обновим, только если он истёк (или скоро истечёт).
        # Если refresh-токен уже недействителен — упадём в обычный вход.
        try:
            api.ensure_token()
            save_tokens(phone, api.access_token, api.refresh_token)
            print(f'Вошли по сохранённому токену (до {api.token_expires_at:%H:%M:%S} UTC)')
            return api
        except Tele2AuthError:
            print('Сохранённый токен больше недействителен, входим заново')

    if password:
        api.authorization(password, password_type='password')
    elif sms_code:
        api.authorization(sms_code)
    else:
        sms_login(api)

    save_tokens(phone, api.access_token, api.refresh_token)
    print(f'Авторизация успешна, токен до {api.token_expires_at:%H:%M:%S} UTC')
    return api


def demo(api: Tele2Api) -> None:
    """Показывает базовые данные абонента и активные лоты Маркета."""
    print(f'\nБаланс: {api.get_balance():.2f} руб.')
    print(f'Остатки: {api.get_rests()}')
    lots = api.get_active_lots()
    print(f'Активных лотов: {len(lots)}')
    for lot in lots:
        print('  ', lot.get('id'), lot.get('trafficType'),
              lot.get('volume'), lot.get('cost'))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description='Пример использования tele2api: логин и чтение данных аккаунта.')
    parser.add_argument('phone', nargs='?', default=DEFAULT_PHONE,
                        help='номер в формате 79991234567 (по умолчанию %(default)s)')
    parser.add_argument('--password', default='',
                        help='постоянный пароль t2 (если не указан — вход по SMS-коду)')
    parser.add_argument('--sms-code', default='',
                        help='готовый SMS-код для входа (без интерактивного ввода)')
    parser.add_argument('--send-code', action='store_true',
                        help='только запросить SMS-код и выйти')
    parser.add_argument('--no-demo', action='store_true',
                        help='только авторизоваться, не запрашивать данные')
    args = parser.parse_args(argv)

    if args.send_code:
        try:
            Tele2Api(args.phone).get_sms_code()
        except Tele2ApiError as e:
            print(f'Ошибка запроса SMS-кода: {e} (код: {e.code})', file=sys.stderr)
            return 1
        print(f'SMS-код отправлен на номер {args.phone}')
        return 0

    try:
        api = build_api(args.phone, args.password, args.sms_code)
        if not args.no_demo:
            demo(api)
    except Tele2AuthError as e:
        print(f'Ошибка авторизации: {e} (код: {e.code})', file=sys.stderr)
        return 2
    except Tele2ApiError as e:
        print(f'Ошибка API: {e} (код: {e.code})', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

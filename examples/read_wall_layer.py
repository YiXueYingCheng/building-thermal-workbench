"""Read a saved layer response from a running local workbench using only the standard library."""
import argparse
import json
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def read_layer(port, batch, index, wall=None, layer=None, date=None):
    base = f'http://127.0.0.1:{port}'
    case = dict(batch=batch, index=index)
    with urlopen(base + '/api/result-timeline/inventory?' + urlencode(case), timeout=90) as response:
        inventory = json.load(response)
    selections = inventory['stack_selections']
    if wall is None:
        return {key: inventory[key] for key in ('batch', 'index', 'city', 'period', 'step_minutes',
                                                 'summary_sha256', 'stack_selections')}
    if not any(item['wall'] == wall and item['layer'] == layer for item in selections):
        raise ValueError('该算例没有保存所选墙和材料层。省略 --wall、--layer、--date 可查看已保存测点。')
    with urlopen(base + '/api/bootstrap', timeout=30) as response:
        token = json.load(response)['token']
    body = dict(**case, wall=wall, layer=layer, date=date)
    request = Request(base + '/api/material-response', data=json.dumps(body).encode('utf-8'),
                      headers={'Content-Type': 'application/json', 'Origin': base, 'X-Workbench-Token': token})
    with urlopen(request, timeout=90) as response:
        result = json.load(response)
    if result['summary_sha256'] != inventory['summary_sha256'] or result['sql_sha256'] != inventory['sql_sha256']:
        raise ValueError('读取期间结果来源已改变，请重新核对所选批次和地点。')
    return result


def main():
    parser = argparse.ArgumentParser(description='列出一个算例的分层测点，或读取所选材料层一天的温度。')
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--batch', required=True)
    parser.add_argument('--index', type=int, required=True)
    parser.add_argument('--wall')
    parser.add_argument('--layer', type=int)
    parser.add_argument('--date', help='模拟月日 MM-DD')
    args = parser.parse_args()
    if sum(value is not None for value in (args.wall, args.layer, args.date)) not in (0, 3):
        parser.error('--wall、--layer、--date 需一起指定')
    try:
        result = read_layer(**vars(args))
    except HTTPError as error:
        parser.exit(1, f'HTTP {error.code} · {error.read().decode("utf-8", errors="replace")}\n')
    except (ValueError, URLError, TimeoutError) as error:
        parser.exit(1, f'{error}\n')
    # Keep redirected JSON portable across Windows consoles and UTF-8 readers.
    json.dump(result, sys.stdout, ensure_ascii=not sys.stdout.isatty())
    print()


if __name__ == '__main__':
    main()

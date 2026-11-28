"""Capture the current ULADIM Today screen using the existing web fixture."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess

from playwright.sync_api import expect, sync_playwright

from tool.check_web_platform import fixture, login


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)

    captures = []
    with fixture() as (origin, _, _, _), sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get('ULADIM_CHROMIUM'),
            args=['--disk-cache-size=1048576'],
        )
        for variant, width, height in (('mobile', 390, 844), ('desktop', 1440, 1000)):
            context = browser.new_context(
                locale='ru-RU',
                timezone_id='Europe/Moscow',
                viewport={'width': width, 'height': height},
                color_scheme='light',
                reduced_motion='reduce',
                service_workers='block',
                is_mobile=variant == 'mobile',
                has_touch=variant == 'mobile',
            )
            page = context.new_page()
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.clock.set_fixed_time(datetime(2026, 11, 17, 12, tzinfo=timezone.utc))
            login(page, origin)
            expect(page.locator('.today-tasks')).to_be_visible()
            expect(page.locator('input[name=quick-task]')).to_be_visible()
            expect(page.locator('[data-summary=expenses]')).to_contain_text('RUB')
            page.evaluate('document.fonts.ready')
            viewport = page.evaluate('() => [document.documentElement.scrollWidth, innerWidth]')
            assert viewport == [width, width], (variant, viewport)
            name = f'today-{variant}.png'
            page.screenshot(path=output / name, animations='disabled')
            assert not errors, (variant, errors)
            captures.append({'viewport': [width, height], 'file': name})
            context.close()
        version = browser.version
        browser.close()

    receipt = {
        'commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip(),
        'browser': f'Chromium {version}',
        'path': '/app',
        'data': 'existing synthetic web fixture',
        'checks': ['today and quick task entry visible', 'RUB expenses visible',
                   'no horizontal overflow', 'no uncaught page errors'],
        'captures': captures,
    }
    (output / 'today-captures.json').write_text(json.dumps(receipt, indent=2) + '\n')


if __name__ == '__main__':
    main()

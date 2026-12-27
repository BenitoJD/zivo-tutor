#!/usr/bin/env python3
"""Validate the curated code verification deck offline (no code execution)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import code_verify


def main() -> int:
    errors = code_verify.validate_deck()
    if errors:
        for err in errors:
            print('FAIL  ' + err)
        print('Deck validation failed: %d error(s)' % len(errors))
        return 1
    print('PASS  curated codereview deck validates (%d cards)' % len(code_verify.load_deck()))
    return 0


if __name__ == '__main__':
    sys.exit(main())

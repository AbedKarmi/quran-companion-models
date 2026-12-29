import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

import build_mosques as builder


def response(**extra):
    data = dict(osm3s={'timestamp_osm_base': '2026-12-29'},
                elements=[dict(type='node', id=1, lat=1, lon=2, tags={})])
    data.update(extra)
    body = io.BytesIO(json.dumps(data).encode())
    body.headers = {}
    return body


class DownloadTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.out = self.work / 'mosques.jsonl'
        self.open = self.enterContext(patch.object(builder.urllib.request, 'urlopen'))
        self.sleep = self.enterContext(patch.object(builder.time, 'sleep'))
        self.sig = self.enterContext(patch.object(builder, 'signal'))
        self.enterContext(patch.object(builder, 'MIN_MOSQUES', 1))

    def test_retry_then_success(self):
        self.open.side_effect = [OSError('unreachable'), OSError('504'), response()]
        builder.mosques(self.work)
        self.assertEqual(json.loads(self.out.read_bytes())['id'], 1)
        self.sleep.assert_called_once_with(120)
        self.assertIn(b'536870912', self.open.call_args.args[0].data)
        self.assertEqual(self.sig.alarm.call_args_list, [call(2400), call(0)])

    def test_exhausted(self):
        self.open.side_effect = [OSError('unreachable'), OSError('504')] * 3
        with self.assertRaisesRegex(SystemExit, 'no Overpass'):
            builder.mosques(self.work)
        self.assertEqual(self.sleep.call_args_list, [call(120), call(300)])
        self.assertFalse(self.out.exists())
        self.sig.alarm.assert_called_with(0)

    def test_partial_response(self):
        self.open.side_effect = [response(remark='timeout'), response(elements=[]),
                                 response(remark='runtime error: out of memory'),
                                 response(osm3s={}), response(remark='timeout'), response(elements=[])]
        with self.assertRaisesRegex(SystemExit, 'no Overpass'):
            builder.mosques(self.work)
        self.assertFalse(self.out.exists())

    def test_deadline_interrupts_read(self):
        self.open.side_effect = lambda *a, **kw: self.sig.signal.call_args.args[1]()
        with self.assertRaisesRegex(SystemExit, '40 minutes'):
            builder.mosques(self.work)
        self.sleep.assert_not_called()
        self.sig.alarm.assert_called_with(0)
        self.sig.signal.assert_called_with(self.sig.SIGALRM, self.sig.signal.return_value)
        self.assertFalse(self.out.exists())


if __name__ == '__main__':
    unittest.main()

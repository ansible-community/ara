# Copyright (c) 2026 The ARA Records Ansible authors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

from unittest import TestCase
from unittest.mock import Mock, patch

from ara.clients.http import AraHttpClient
from ara.clients.utils import active_client


class HttpClientTestCase(TestCase):
    @patch("ara.clients.http.requests.Session")
    def test_isolated_client_uses_a_separate_session(self, session):
        session.side_effect = [Mock(), Mock()]
        auth = Mock()
        cert = ("client.crt", "client.key")
        client = AraHttpClient(endpoint="https://ara.example.com", auth=auth, cert=cert, timeout=10, verify="ca.crt")

        isolated_client = client.isolated()

        self.assertIsNot(client, isolated_client)
        self.assertIs(active_client(), client)
        self.assertIsNot(client.client.http, isolated_client.client.http)
        self.assertEqual(isolated_client.endpoint, client.endpoint)
        self.assertEqual(isolated_client.auth, auth)
        self.assertEqual(isolated_client.cert, cert)
        self.assertEqual(isolated_client.timeout, client.timeout)
        self.assertEqual(isolated_client.verify, client.verify)
        self.assertEqual(session.call_count, 2)

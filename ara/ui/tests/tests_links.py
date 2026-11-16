# Copyright (c) 2026 The ARA Records Ansible authors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""
The web ui is a graph of links: every page of a recording points at the api object it renders, at
the reports of the objects related to it, at filtered views of the lists, and at the assets it is
drawn with. Those links are built by templates out of reverse()'d urls and object ids, so the ways
they break are silent: a route that moved, a link assembled around the wrong id, an asset renamed.
Nothing but a click at the exact moment reveals any of it.

This suite is the click: every page the recording has is rendered, every internal link it displays
is collected the way a browser reads the page, and every one of them is requested. A link the
recording renders but the server does not answer is a broken link, and after this suite it fails
the build instead of a user.

Only links this application is expected to serve are followed. Pages also link to the project's
documentation and other places on the internet, which this suite cannot test and which may move
without anything being wrong, and the distributed index links to the siblings of archived
databases, which only a server running in distributed sqlite mode routes at all: that page has its
own route test instead.
"""

from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from django.urls import reverse

from ara.api.tests.base import RecordedPlaybookTestCase


class LinkCollector(HTMLParser):
    """
    Collect every url a browser could follow from a rendered page.

    Links to anchors of the very page are collected like any other url but are not worth
    requesting, and the crawl skips them. What matters is what navigation is made of: the targets
    of links, the stylesheets and icons they reference, and the scripts and images they load.
    """

    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag in ("a", "link"):
            url = attributes.get("href")
        elif tag in ("script", "img"):
            url = attributes.get("src")
        else:
            return
        if url:
            self.urls.append(url)


class RecordingLinkCrawlTestCase(RecordedPlaybookTestCase):
    """
    Every internal link rendered by any page of the recording, requested once.
    """

    def pages(self):
        """
        Every page the recording has: the lists, and one report per recorded object.
        """
        urls = [
            reverse("ui:index"),
            reverse("ui:host_index"),
            # The list of every host of the playbook renders rows the latest view does not
            "%s?latest=false" % reverse("ui:host_index"),
            # Pagination links exist only while there are pages to link: one host per screen and
            # one page in from the ends is the view where first, previous, next and last are all
            # rendered at once. They are assembled by a pagination class only the ui uses.
            "%s?limit=1&offset=1" % reverse("ui:host_index"),
            reverse("ui:task_index"),
            reverse("ui:playbook", args=[self.playbook.pk]),
        ]
        for host in self.recording.hosts.values():
            urls.append(reverse("ui:host", args=[host.pk]))
        for result in self.recording.results:
            urls.append(reverse("ui:result", args=[result.pk]))
        for file in self.recording.files.values():
            urls.append(reverse("ui:file", args=[file.pk]))
        for record in self.recording.records.values():
            urls.append(reverse("ui:record", args=[record.pk]))
        return urls

    def is_internal(self, url):
        """
        Whether ``url`` is something this server is expected to answer.
        """
        parts = urlsplit(url)
        if parts.scheme == "" and parts.netloc != "":
            # //host/path carries a host name the way an absolute url does, and it is not ours
            return False
        if parts.scheme in ("http", "https"):
            # The test server answers under this host name, the way a deployment would
            return parts.netloc in ("", "testserver")
        return parts.scheme == ""

    def target_of(self, page, url):
        """
        The path to request for ``url`` as displayed on ``page``: anchors are dropped, because a
        server never sees them, and relative links resolve against the page that carries them.
        """
        target = urljoin(page, url.strip())
        return urlsplit(target)._replace(fragment="").geturl()

    def test_every_link_of_the_recording_answers(self):
        """
        Render every page of the recording and request every internal link it displays.
        """
        # Remembered by target so a link many pages share is requested once, and so a failure can
        # name the page that displayed the link.
        origins = {}
        for page_url in self.pages():
            response = self.client.get(page_url)
            self.assertEqual(200, response.status_code, "GET %s answered %s" % (page_url, response.status_code))

            collector = LinkCollector()
            collector.feed(response.content.decode("utf-8"))
            internal = []
            for link in collector.urls:
                link = link.strip()
                # A link to an anchor of the very page is a place in it, not a way out of it: a
                # server never sees those, and requesting one would only read the page twice.
                if not link or link.startswith("#"):
                    continue
                if not self.is_internal(link):
                    continue
                internal.append(self.target_of(page_url, link))

            # A family a page renders none of can never fail this crawl, and every report page of
            # a recording carries all three: a link to the api object of what it shows, a link to
            # another page of the recording, and the assets the page is drawn with.
            api = set(target for target in internal if urlsplit(target).path.startswith("/api"))
            assets = set(target for target in internal if urlsplit(target).path.startswith("/static"))
            others = set(internal) - api - assets
            self.assertTrue(api, "GET %s rendered no link to the api" % page_url)
            self.assertTrue(assets, "GET %s rendered no link to a static asset" % page_url)
            self.assertTrue(others, "GET %s rendered no link to another page of the ui" % page_url)

            for target in internal:
                if target in origins:
                    continue
                origins[target] = page_url
                response = self.client.get(target)
                self.assertTrue(
                    200 <= response.status_code < 300,
                    "GET %s answered %s (a link on %s)" % (target, response.status_code, origins[target]),
                )

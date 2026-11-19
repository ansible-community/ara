# Copyright (c) 2026 The ARA Records Ansible authors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""
Best effort display of the ``results`` key of a task result's content.

ansible-core stores the items of a looped task in ``results``, a list of dicts,
but modules are free to return arbitrary data under that same key: the
package, dnf and yum modules return a flat list of strings and other modules
may return a plain string or a plain dict.

Django templates cannot branch on types (``is`` is python's identity operator
and an unknown test silently evaluates to false), so the categorization of the
items happens here where it can be tested in python.
"""

from collections.abc import Mapping, Sequence

from django import template

register = template.Library()


def categorize(results):
    """
    Splits the value of ``results`` into a pair of (items to display as a list,
    items to display as nested result tables).

    Anything that is not a mapping is displayed as a list item: strings of a
    package transaction the way the package modules return them, but numbers or
    None as well rather than hiding them.
    """

    if isinstance(results, str):
        return [results], []
    if isinstance(results, Mapping):
        return [], [dict(results)]
    if not isinstance(results, Sequence):
        return [results], []
    return (
        [item for item in results if not isinstance(item, Mapping)],
        [item for item in results if isinstance(item, Mapping)],
    )


@register.inclusion_tag("partials/nested_results.html")
def nested_results(results):
    string_results, mapping_results = categorize(results)
    return {"string_results": string_results, "results": mapping_results}

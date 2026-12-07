# Copyright (c) 2026 The ARA Records Ansible authors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

import os
import nox

DEVNULL = open(os.devnull, 'wb')

VARIATIONS = [
    # python,   ansible_core,   ara,    mitogen
    ('3.11',    '2.14.18',      False,  False),
    ('3.11',    '2.14.18',      False,  '0.3.55'),
    ('3.11',    '2.14.18',      True,   False),
    ('3.11',    '2.14.18',      True,   '0.3.55'),
    ('3.14',    '2.22.1',       False,  False),
    ('3.14',    '2.22.1',       False,  '0.3.55'),
    ('3.14',    '2.22.1',       True,   False),
    ('3.14',    '2.22.1',       True,   '0.3.55'),
]

# Prefer uv to create virtual environments, fall back to virtualenv.
# Overridden by $NOX_DEFAULT_VENV_BACKEND=... or nox --default-venv-backend ...
# https://nox.thea.codes/en/stable/usage.html#changing-the-sessions-default-backend
nox.options.default_venv_backend = 'uv|virtualenv'


@nox.session
@nox.parametrize('python,ansible_core,ara,mitogen', VARIATIONS)
def bench(
    session: nox.Session,
    ansible_core: str,
    ara: bool,
    mitogen: bool|str,
) -> None:
    session.install(f'ansible-core=={ansible_core}')
    env = {
        'ANSIBLE_FORKS': '50',
    }

    if ara:
        session.install('.')
        env.update({
            'ANSIBLE_CALLBACK_PLUGINS': f'{session.env_dir}/lib/python{session.python}/site-packages/ara/plugins/callback',
            'ARA_API_CLIENT': 'http',
            'ARA_API_SERVER': 'http://127.0.0.1:8000',
            'ARA_CALLBACK_THREADS': '4',
        })

    if mitogen:
        session.install(f'mitogen=={mitogen}')
        env.update({
            'ANSIBLE_STRATEGY': 'mitogen_linear',
            'ANSIBLE_STRATEGY_PLUGINS': f'{session.env_dir}/lib/python{session.python}/site-packages/ansible_mitogen/plugins/strategy',
        })

    # If execution is successful: don't print playbook output, capture it.
    # If any error occurs (process status != 0), then print output and fail.
    output: str = session.run(
        'time',
        'ansible-playbook',
        'tests/integration/benchmark.yaml',
        '-e', 'benchmark_host_count=100',
        '-e', 'benchmark_task_count=100',
        env=env,
        external=True,
        silent=True,
    )

    # Last line of successful execution contains the output of `time`
    session.log(f'{session.name}, {output.splitlines()[-1]}')

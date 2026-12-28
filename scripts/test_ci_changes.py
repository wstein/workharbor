"""Docs-only pull request classification must fail closed."""
import importlib.util
import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

SPEC = importlib.util.spec_from_file_location('ci_changes', Path(__file__).with_name('ci_changes.py'))
changes = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(changes)

REGULAR = '100644'


def entry(path, old=REGULAR, new=REGULAR):
    return (old, new, path)


class ClassifyTests(unittest.TestCase):
    def test_prose_outside_pinned_paths_is_docs_only(self):
        for path in ('docs/adr/0009-new.md', 'docs/exec-plans/x.md', 'docs/product.md', 'docs/design/a/b.md',
                     'docs/archive/workharbor-old/docs/content/x.md', 'specs/006-whr-cli/spec.md',
                     'specs/009-host-setup-wizard/contracts/protocol.md'):
            with self.subTest(path=path):
                self.assertTrue(changes.docs_only([entry(path)]))

    def test_added_and_deleted_prose_is_docs_only(self):
        self.assertTrue(changes.docs_only([entry('docs/adr/a.md', '000000'), entry('docs/adr/b.md', new='000000')]))

    def test_paths_read_or_hash_pinned_by_checks_are_not_docs(self):
        # Each is read by a test or pinned by hash/tree id; a prose edit can turn it red.
        for path in ('README.md', 'AGENTS.md', 'WORKFLOW.md', 'docs/releasing.md', 'docs/container-runtime.md',
                     'docs/development/symphony.md', 'docs/development/devcontainer-matrix.md',
                     'specs/001-workspace-lifecycle/tasks.md', 'specs/002-symphony-doc-smoke/spec.md',
                     'specs/003-single-task-entry/plan.md', 'specs/005-provider-aware-orchestration/contracts/cli-and-host.md',
                     '.specify/memory/constitution.md', 'contracts/README.md', 'tests/fixtures/single-task/spec.md',
                     'apps/whr/README.md'):
            with self.subTest(path=path):
                self.assertFalse(changes.docs_only([entry(path)]))

    def test_anything_else_is_not_docs(self):
        for path in ('scripts/check_ci.py', '.github/workflows/check.yml', 'apps/whr/main.go', 'docs/adr/a.json',
                     'docs/adr/a.md.sh', 'docs/adr/a.MD', 'docs/adr', 'docs/adrx/a.md', 'docs/product.md/x', '.tool-versions',
                     'Makefile', 'contracts/cli/commands.json', 'docs/adr/../../scripts/x.md', '/docs/adr/a.md',
                     'docs/adr/a\n.md', 'docs/adr/a.md\\x', ''):
            with self.subTest(path=path):
                self.assertFalse(changes.docs_only([entry(path)]))

    def test_prose_directory_entries_end_at_the_trailing_slash(self):
        # 'specs/006-whr-cli/' is a directory prefix: siblings sharing its name and the bare name are not prose.
        for path in ('specs/006-whr-cli-extra/x.md', 'specs/006-whr-cli', 'specs/006-whr-cli.md',
                     'specs/006-whr-clix/spec.md', 'specs/006-whr-cl/spec.md', 'specs/006-whr-cli/x.md.txt'):
            with self.subTest(path=path):
                self.assertFalse(changes.docs_only([entry(path)]))
        self.assertTrue(changes.docs_only([entry('specs/006-whr-cli/sub/x.md')]))

    def test_one_unknown_path_makes_the_whole_change_full(self):
        self.assertFalse(changes.docs_only([entry('docs/adr/a.md'), entry('scripts/x.py')]))

    def test_empty_change_is_unsure(self):
        self.assertFalse(changes.docs_only([]))

    def test_symlink_executable_and_submodule_modes_are_not_docs(self):
        for mode in ('120000', '100755', '160000', '040000', 'zzz'):
            for old, new in ((mode, REGULAR), (REGULAR, mode), (mode, mode)):
                with self.subTest(old=old, new=new):
                    self.assertFalse(changes.docs_only([entry('docs/adr/a.md', old, new)]))


def needs(changes_result='success', docs_only='false', **results):
    jobs = {'docs': 'skipped', 'bootstrap': 'skipped', 'macos-pty': 'skipped', 'macos-hostsetup': 'skipped',
            'macos-dotfiles': 'skipped'}
    jobs.update({name.replace('_', '-'): result for name, result in results.items()})
    value = {name: {'result': result, 'outputs': {}} for name, result in jobs.items()}
    value['changes'] = {'result': changes_result, 'outputs': {'docs_only': docs_only}}
    return value


FULL = dict(bootstrap='success', macos_pty='success', macos_hostsetup='success', macos_dotfiles='success')


class GateTests(unittest.TestCase):
    def test_full_run_requires_bootstrap_and_no_docs_job(self):
        self.assertTrue(changes.gate(needs(**FULL)))
        for result in ('failure', 'cancelled', 'abandoned', 'skipped'):
            self.assertFalse(changes.gate(needs(**dict(FULL, bootstrap=result))))
        self.assertFalse(changes.gate(needs(docs='success', **FULL)))

    def test_full_run_reports_nonblocking_macos_results(self):
        for name in ('macos_pty', 'macos_hostsetup', 'macos_dotfiles'):
            for result in ('failure', 'cancelled', 'abandoned'):
                with self.subTest(name=name, result=result):
                    context = needs(**dict(FULL, **{name: result}))
                    output = io.StringIO()
                    with redirect_stdout(output):
                        status = changes.main(['--gate'], env={'NEEDS': json.dumps(context)})
                    self.assertEqual(0, status)
                    self.assertIn(f"{name.replace('_', '-')}: {result} (non-blocking)", output.getvalue())
                    context['bootstrap']['result'] = 'failure'
                    self.assertFalse(changes.gate(context))

    def test_full_run_requires_known_results_for_all_jobs(self):
        for name in ('changes', 'bootstrap', 'docs', 'macos-pty', 'macos-hostsetup', 'macos-dotfiles'):
            context = needs(**FULL)
            del context[name]
            self.assertFalse(changes.gate(context))
        for name in ('macos_pty', 'macos_hostsetup', 'macos_dotfiles'):
            for result in ('skipped', 'unknown', None):
                with self.subTest(name=name, result=result):
                    self.assertFalse(changes.gate(needs(**dict(FULL, **{name: result}))))

    def test_docs_only_run_needs_the_docs_job_and_skips_the_rest(self):
        self.assertTrue(changes.gate(needs(docs_only='true', docs='success')))
        for result in ('failure', 'cancelled', 'abandoned', 'skipped'):
            self.assertFalse(changes.gate(needs(docs_only='true', docs=result)))
        self.assertFalse(changes.gate(needs(docs_only='true', docs='success', bootstrap='success')))
        self.assertFalse(changes.gate(needs(docs_only='true', docs='success', macos_pty='success')))

    def test_failed_detection_is_full_and_never_passes_on_its_own(self):
        self.assertFalse(changes.gate(needs('failure', '', **FULL)))
        self.assertFalse(changes.gate(needs('failure', 'true', docs='success')))
        self.assertFalse(changes.gate(needs('cancelled', '', docs='success')))
        self.assertFalse(changes.gate(needs('abandoned', 'false', **FULL)))

    def test_unexpected_values_fail(self):
        self.assertFalse(changes.gate(needs(docs_only='yes', docs='success')))
        self.assertFalse(changes.gate({}))
        self.assertFalse(changes.gate(None))
        self.assertFalse(changes.gate({'changes': {'result': 'success'}}))
        missing = needs(**FULL)
        del missing['macos-pty']
        self.assertFalse(changes.gate(missing))

    def test_main_gate_exit_status_comes_from_the_needs_context(self):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(0, changes.main(['--gate'], env={'NEEDS': json.dumps(needs(**FULL))}))
            self.assertEqual(1, changes.main(['--gate'], env={'NEEDS': json.dumps(needs(bootstrap='failure'))}))
            self.assertEqual(1, changes.main(['--gate'], env={'NEEDS': 'not json'}))
            self.assertEqual(1, changes.main(['--gate'], env={}))


class GitTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
        self.env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull, GIT_AUTHOR_NAME='t',
                        GIT_AUTHOR_EMAIL='t@example.invalid', GIT_COMMITTER_NAME='t', GIT_COMMITTER_EMAIL='t@example.invalid')
        self.git('init', '-q', '-b', 'main')
        self.write('docs/adr/a.md', 'a\n')
        self.write('docs/adr/old.md', 'old\n')
        self.write('scripts/x.py', 'x = 1\n')
        self.base = self.commit('base')

    def git(self, *args):
        return subprocess.run(['git', *args], cwd=self.root, env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def write(self, name, text):
        path = self.root/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def commit(self, message):
        self.git('add', '-A')
        self.git('commit', '-q', '-m', message)
        return self.git('rev-parse', 'HEAD')

    def classify(self, base=None, head=None, event='pull_request'):
        return changes.classify(self.root, event, base or self.base, head or self.git('rev-parse', 'HEAD'), env=self.env)

    def test_prose_edit_add_and_delete(self):
        self.write('docs/adr/a.md', 'changed\n')
        self.write('docs/adr/new.md', 'new\n')
        (self.root/'docs/adr/old.md').unlink()
        self.commit('docs')
        self.assertTrue(self.classify())

    def test_rename_out_of_prose_counts_the_source_and_target(self):
        self.git('mv', 'scripts/x.py', 'docs/adr/x.md')
        self.commit('move')
        self.assertFalse(self.classify())

    def test_code_change_is_full(self):
        self.write('docs/adr/a.md', 'changed\n')
        self.write('scripts/x.py', 'x = 2\n')
        self.commit('mixed')
        self.assertFalse(self.classify())

    def test_symlink_and_mode_changes_are_full(self):
        (self.root/'docs/adr/a.md').unlink()
        (self.root/'docs/adr/a.md').symlink_to('../../scripts/x.py')
        self.commit('link')
        self.assertFalse(self.classify())
        (self.root/'docs/adr/a.md').unlink()
        self.write('docs/adr/a.md', 'a\n')
        (self.root/'docs/adr/a.md').chmod(0o755)
        self.commit('mode')
        self.assertFalse(self.classify(base=self.git('rev-parse', 'HEAD~1')))

    def test_diff_is_against_the_merge_base_not_the_moved_base(self):
        self.git('checkout', '-q', '-b', 'topic')
        self.write('docs/adr/a.md', 'topic\n')
        head = self.commit('topic')
        self.git('checkout', '-q', 'main')
        self.write('scripts/x.py', 'x = 3\n')
        moved = self.commit('main moved')
        self.assertTrue(self.classify(base=moved, head=head))

    def test_unsure_inputs_are_full(self):
        self.write('docs/adr/a.md', 'changed\n')
        head = self.commit('docs')
        self.assertTrue(self.classify(head=head))
        self.assertFalse(self.classify(event='push'))
        self.assertFalse(self.classify(event=''))
        self.assertFalse(self.classify(base='0' * 40, head=head))
        self.assertFalse(self.classify(base='main', head=head))
        self.assertFalse(self.classify(base=self.base.upper(), head=head))
        self.assertFalse(self.classify(base=self.base, head=self.base))
        self.assertFalse(changes.classify(self.root/'missing', 'pull_request', self.base, head, env=self.env))

    def test_main_writes_output_and_never_raises(self):
        self.write('docs/adr/a.md', 'changed\n')
        head = self.commit('docs')
        output = self.root.parent/(self.root.name + '.out')
        self.addCleanup(lambda: output.exists() and output.unlink())
        env = dict(self.env, GITHUB_OUTPUT=str(output))
        args = ['--root', str(self.root), '--event', 'pull_request', '--base', self.base, '--head', head]
        with redirect_stdout(io.StringIO()):
            self.assertEqual(0, changes.main(args, env=env))
            self.assertEqual(0, changes.main(args[:-1] + ['not-a-sha'], env=env))
            with redirect_stderr(io.StringIO()):
                self.assertEqual(0, changes.main(['--bogus'], env=env))
        self.assertEqual('docs_only=true\ndocs_only=false\ndocs_only=false\n', output.read_text())

    def test_main_unexpected_error_fails_closed_with_a_diagnostic(self):
        output = self.root.parent/(self.root.name + '.out')
        self.addCleanup(lambda: output.exists() and output.unlink())
        env = dict(self.env, GITHUB_OUTPUT=str(output))
        args = ['--root', str(self.root), '--event', 'pull_request', '--base', self.base, '--head', self.base]

        def boom(*_args, **_kwargs):
            raise RuntimeError('boom')

        original = changes.classify
        changes.classify = boom
        self.addCleanup(setattr, changes, 'classify', original)
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            self.assertEqual(0, changes.main(args, env=env))
        self.assertEqual('docs_only=false\n', stdout.getvalue())
        self.assertEqual('Change detection failed: boom\n', stderr.getvalue())
        self.assertEqual('docs_only=false\n', output.read_text())


if __name__ == '__main__':
    unittest.main()

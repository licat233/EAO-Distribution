"""Optional isolated Hermes integration gate; never edits a production Profile.

Set EAO_HERMES_REPO to a local Hermes checkout to run the runtime portion.
The in-process policy tests continue to run independently of Hermes.
"""
import os
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path


HERE = Path(__file__).resolve().parents[1]


class LiveHermesSkillManagerContract(unittest.TestCase):
    def test_isolated_learner_and_source_repair(self):
        hermes = os.environ.get('EAO_HERMES_REPO')
        if not hermes:
            self.skipTest('EAO_HERMES_REPO not configured')
        hermes = Path(hermes)
        python = hermes / 'venv' / 'bin' / 'python'
        self.assertTrue(python.is_file())
        with tempfile.TemporaryDirectory(prefix='eao-skill-contract-') as tmp:
            root = Path(tmp)
            home = root / 'profiles' / 'operations'
            skills = home / 'skills'
            skills.mkdir(parents=True)
            source_root = root / 'repo' / 'skills' / 'shared' / 'department'
            source = source_root / 'test-bound-source'
            source.mkdir(parents=True)
            (source / 'SKILL.md').write_text(
                '---\nname: test-bound-source\ndescription: Use when testing a bound source Skill.\n---\n'
                '# Process\nOriginal reusable rule.\n', encoding='utf-8'
            )
            (skills / source.name).symlink_to(source, target_is_directory=True)
            sales_skills = root / 'profiles' / 'sales' / 'skills'
            sales_skills.mkdir(parents=True)
            (sales_skills / source.name).symlink_to(source, target_is_directory=True)
            # No production mounts, Profile data, shared repo contents or settings.
            (home / 'config.yaml').write_text('skills:\n  write_approval: false\n'
                                                    '  guard_agent_created: true\n')
            script = textwrap.dedent('''
                import json, os, pathlib, sys
                sys.path.insert(0, sys.argv[1])
                from policy import SkillMutationGuard
                from tools.skill_manager_tool import skill_manage, _skill_lock_path
                home, source_root, source = map(pathlib.Path, sys.argv[2:5])
                guard = SkillMutationGuard.from_config(
                    profile_name='operations', learning_root=str(home/'skills'),
                    allowed_namespace='learned-', source_repair_roots=[str(source_root)])
                create = {'operations': [{'action':'create', 'name':'learned-example',
                    'content':'---\\nname: learned-example\\ndescription: Use when testing an isolated lesson.\\n---\\n# Learning\\nFirst lesson.\\n'}]}
                assert guard.pre_tool_call(tool_name='skill_manage',args=create) is None
                op = create['operations'][0]
                result = json.loads(skill_manage(**op))
                assert result['success'], result
                refine={'operations':[{'action':'patch', 'name':'learned-example',
                    'old_string':'First lesson.', 'new_string':'Refined lesson.'}]}
                assert guard.pre_tool_call(tool_name='skill_manage',args=refine) is None
                result = json.loads(skill_manage(**refine['operations'][0]))
                assert result['success'], result
                assert 'Refined lesson.' in (home/'skills'/'learned-example'/'SKILL.md').read_text()
                patch={'operations':[{'action':'patch','name':'test-bound-source',
                    'old_string':'Original reusable rule.', 'new_string':'Refined reusable rule.'}]}
                directive = guard.pre_tool_call(tool_name='skill_manage',args=patch)
                assert directive['action']=='modify', directive
                args = {**patch, **directive['args']}
                assert args['operations'] is None
                result = json.loads(skill_manage(**args))
                assert result['success'], result
                assert 'Refined reusable rule.' in (source/'SKILL.md').read_text()
                assert (home/'skills'/'test-bound-source').is_symlink()
                first_lock = _skill_lock_path('test-bound-source')
                assert first_lock.parent.name == '.skill-source-locks'
                os.environ['HERMES_HOME'] = str(home.parent/'sales')
                try:
                    assert _skill_lock_path('test-bound-source') == first_lock
                finally:
                    os.environ['HERMES_HOME'] = str(home)
                print('isolated full loop PASS: create, refine, patch source, preserve symlink, cross-profile lock')
            ''')
            env = dict(os.environ, HERMES_HOME=str(home))
            run = subprocess.run(
                [str(python), '-c', script, str(HERE), str(home), str(source_root), str(source)],
                cwd=hermes, env=env, capture_output=True, text=True, timeout=50,
            )
            self.assertEqual(run.returncode, 0, run.stdout + '\n' + run.stderr)
            self.assertIn('full loop PASS', run.stdout)


if __name__ == '__main__':
    unittest.main()

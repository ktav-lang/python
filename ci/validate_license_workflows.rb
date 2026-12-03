require 'yaml'

# Static integration contract for the native/musllinux license release
# path. Lives in a FILE (not an inline `run:` script) so that literal
# GitHub Actions expressions compared below are NOT interpolated before
# execution — the caller must reference the exact PR head expression.
%w[musllinux-evidence.yml release-license-evidence.yml].each do |file|
  jobs = YAML.load_file(".github/workflows/#{file}").fetch('jobs')
  abort "missing musllinux jobs in #{file}" unless %w[static-libgcc musllinux-runtime].all? { |name| jobs.key?(name) }
end
path = './.github/workflows/release-license-evidence.yml'
reusable = YAML.load_file(path)
triggers = reusable['on'] || reusable[true]
abort 'missing workflow_call contract' unless triggers.fetch('workflow_call').fetch('inputs').fetch('source-ref').fetch('required')
pr_head = '${{ github.event.pull_request.head.sha }}'
caller = YAML.load_file('.github/workflows/release-license-check.yml').fetch('jobs').fetch('musllinux-release')
abort 'wrong release evidence caller' unless caller.fetch('uses') == path
abort 'release evidence source must be the current PR head' unless caller.fetch('with').fetch('source-ref') == pr_head
release = YAML.load_file('.github/workflows/release.yml').fetch('jobs')
job = release.fetch('musllinux')
abort 'release uses a different build path' unless job.fetch('uses') == path
abort 'release source must follow the caller commit' unless job.fetch('with').fetch('source-ref').include?('github.sha')
abort 'publish is not gated on musllinux verification' unless release.fetch('release').fetch('needs').include?('musllinux')
native_path = './.github/workflows/native-release-build.yml'
native_workflow = YAML.load_file(native_path)
native_triggers = native_workflow['on'] || native_workflow[true]
abort 'missing native workflow contract' unless native_triggers.fetch('workflow_call').fetch('inputs').fetch('source-ref').fetch('required')
targets = native_workflow.fetch('jobs').fetch('native').fetch('strategy').fetch('matrix').fetch('include').map { |item| item.fetch('target') }
gnu_targets = native_workflow.fetch('jobs').fetch('windows-gnu').fetch('strategy').fetch('matrix').fetch('include').map { |item| item.fetch('target') }
abort 'Windows GNU release must cover both gnullvm CPUs' unless gnu_targets.sort == %w[aarch64-pc-windows-gnullvm x86_64-pc-windows-gnullvm].sort
expected = %w[x86_64-unknown-linux-gnu aarch64-unknown-linux-gnu x86_64-apple-darwin aarch64-apple-darwin x86_64-pc-windows-gnullvm aarch64-pc-windows-gnullvm]
abort 'incomplete combined native release target matrix' unless (targets + gnu_targets).sort == expected.sort
caller = YAML.load_file('.github/workflows/release-license-check.yml').fetch('jobs').fetch('native-release')
abort 'wrong native release evidence caller' unless caller.fetch('uses') == native_path
abort 'native evidence source must be the current PR head' unless caller.fetch('with').fetch('source-ref') == pr_head
native = release.fetch('native')
abort 'production native build differs from CI' unless native.fetch('uses') == native_path
abort 'production native source must follow caller commit' unless native.fetch('with').fetch('source-ref').include?('github.sha')
abort 'publish is not gated on native verification' unless release.fetch('release').fetch('needs').include?('native')
%w[release github-release].each do |name|
  downloads = release.fetch(name).fetch('steps').select { |step| step['uses'].to_s.start_with?('actions/download-artifact@') }
  abort "unsafe artifact download in #{name}" unless downloads.length == 1 && downloads[0].fetch('with').fetch('pattern') == 'wheels-*'
end

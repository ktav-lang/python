require 'yaml'

# Точные source/CPU/resource gates: ЛОКАЛЬНАЯ production Windows GNU job
# в native-release-build.yml (исторический 0.8.1 probe остаётся отдельно,
# но не является production-путём).
def validate_python_gnu_contract(native)
  job = native.fetch('jobs').fetch('windows-gnu')
  raise 'GNU must be a local production job, not a reusable caller' unless job['uses'].nil?
  raise 'GNU source is not forwarded' unless job.fetch('env').fetch('SOURCE_REF') == '${{ inputs.source-ref }}'
  matrix = job.fetch('strategy').fetch('matrix').fetch('include').map do |item|
    [item.fetch('os'), item.fetch('target'), item.fetch('label'), item.fetch('python-arch'), item.fetch('python-version')]
  end
  expected = [
    ['windows-latest', 'x86_64-pc-windows-gnullvm', 'windows-x86_64', 'x64', '3.13.16'],
    ['windows-11-arm', 'aarch64-pc-windows-gnullvm', 'windows-aarch64', 'arm64', '3.13.17'],
  ]
  raise 'wrong genuine CPU/source-library matrix' unless matrix.sort == expected.sort
  steps = job.fetch('steps')
  checkouts = steps.select { |item| item['uses'].to_s.start_with?('actions/checkout@') }
  source_checkout = checkouts.last
  raise 'GNU source checkout is not the exact caller ref' unless source_checkout &&
    source_checkout.dig('with', 'ref') == '${{ inputs.source-ref }}' &&
    source_checkout.dig('with', 'submodules') == 'recursive' &&
    source_checkout.dig('with', 'persist-credentials') == false
  required = [
    'Preserve packaging tools from the workflow revision',
    'Restore packaging tools without changing binding sources',
    'Resolve and verify the pinned Rust core',
    'Install exact SDK and bind real matching-CPU CPython import libraries',
    'Prepare complete source-bound Python GNU and CPython original grants',
    'Build the native stable-ABI wheel for the genuine GNU target',
    'Inspect actual PE and run the release Python tests against the installed wheel',
    'Verify complete actual wheel and exact retained-input/source-grant binding',
  ]
  required.each do |name|
    step = steps.find { |item| item['name'] == name }
    raise "missing mandatory GNU gate #{name}" unless step && !step.key?('if') && !step['continue-on-error']
  end
  uploads = steps.select { |item| item['uses'].to_s.start_with?('actions/upload-artifact@') }
  wheels = uploads.select { |item| item.fetch('with').fetch('name').start_with?('wheels-') }
  raise 'wrong GNU native release role' unless wheels.length == 1 && wheels[0].fetch('with').fetch('name') == 'wheels-native-${{ matrix.label }}' && wheels[0].fetch('with').fetch('path') == 'dist/*.whl' && !wheels[0].key?('if') && !wheels[0]['continue-on-error']
  verify_index = steps.index { |item| item['name'] == required[-1] }
  raise 'wheel upload precedes complete source/grant acceptance' unless verify_index < steps.index(wheels[0])
  evidence = uploads.select { |item| item.fetch('with').fetch('name').start_with?('native-license-evidence-') }
  raise 'GNU evidence upload must stay inert diagnostics only' unless evidence.length == 1 && evidence[0].key?('if') && evidence[0].fetch('with').fetch('if-no-files-found') == 'warn'
  true
end

native = YAML.load_file('.github/workflows/native-release-build.yml')
validate_python_gnu_contract(native)
mutations = [
  ->(n) { n.fetch('jobs').fetch('windows-gnu')['uses'] = './.github/workflows/windows-gnu-pyo3-probe.yml' },
  ->(n) { n.fetch('jobs').fetch('windows-gnu').fetch('env')['SOURCE_REF'] = '566bbfce6c6b48387d7a0a089939a26744013dea' },
  ->(n) { n.fetch('jobs').fetch('windows-gnu').fetch('strategy').fetch('matrix').fetch('include')[1]['os'] = 'windows-latest' },
  ->(n) { n.fetch('jobs').fetch('windows-gnu').fetch('strategy').fetch('matrix').fetch('include')[0]['python-version'] = '3.13' },
  ->(n) { n.fetch('jobs').fetch('windows-gnu').fetch('strategy').fetch('matrix').fetch('include')[0]['python-arch'] = 'arm64' },
  ->(n) { n.fetch('jobs').fetch('windows-gnu').fetch('steps').select { |s| s['uses'].to_s.start_with?('actions/checkout@') }.last.fetch('with')['ref'] = 'unreviewed' },
  ->(n) { n.fetch('jobs').fetch('windows-gnu').fetch('steps').find { |s| s['name'] == 'Prepare complete source-bound Python GNU and CPython original grants' }['continue-on-error'] = true },
  ->(n) { n.fetch('jobs').fetch('windows-gnu').fetch('steps').find { |s| s['name'] == 'Verify complete actual wheel and exact retained-input/source-grant binding' }['if'] = 'false' },
  ->(n) { n.fetch('jobs').fetch('windows-gnu').fetch('steps').find { |s| s.dig('with', 'name') == 'wheels-native-${{ matrix.label }}' }['if'] = 'always()' },
  ->(n) {
    steps = n.fetch('jobs').fetch('windows-gnu').fetch('steps')
    wheels = steps.find { |s| s.dig('with', 'name') == 'wheels-native-${{ matrix.label }}' }
    steps.delete(wheels)
    gate = steps.index { |s| s['name'] == 'Restore packaging tools without changing binding sources' }
    steps.insert(gate, wheels)
  },
]
mutations.each_with_index do |mutation, index|
  candidate = Marshal.load(Marshal.dump(native))
  mutation.call(candidate)
  rejected = false
  begin
    validate_python_gnu_contract(candidate)
  rescue RuntimeError, KeyError
    rejected = true
  end
  raise "missing GNU negative regression rejection #{index}" unless rejected
end
puts 'local production Python GNU source/CPU/original-grant/consumer/release gates verified; 10 negative mutations rejected'

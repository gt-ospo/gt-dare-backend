# A CMU merge can bring back an SSH job that would run on a GT dev push.
require 'yaml'

%w[deploy-staging.yml deploy.yml].each do |name|
  file = File.expand_path("../.github/workflows/#{name}", __dir__)
  jobs = YAML.safe_load(File.read(file)).fetch('jobs')
  abort "#{name} has no jobs to check" if jobs.empty?

  jobs.each do |id, job|
    next if job['if'] == "github.repository == 'cmudco/dare-backend'"

    abort "Restrict #{name} job #{id} to cmudco/dare-backend before merging"
  end
  puts "PASS #{name} restricted to CMU"
end

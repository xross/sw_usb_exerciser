// This file relates to internal XMOS infrastructure and should be ignored by external users

@Library('xmos_jenkins_shared_library@v0.57.0') _

getApproval()

pipeline {

  agent none

  parameters {
    string(
      name: 'TOOLS_VERSION',
      defaultValue: '15.3.1',
      description: 'The XTC tools version'
    )
    string(
      name: 'XMOSDOC_VERSION',
      defaultValue: 'feature/sphinx-needs',
      description: 'The xmosdoc version'
    )
  }

  options {
    skipDefaultCheckout()
    timestamps()
    buildDiscarder(xmosDiscardBuildSettings(onlyArtifacts = false))
  }

  stages {
    stage('Build and test') {
      agent {
        label 'documentation && x86_64 && linux'
      }
      stages {
        stage('Checkout') {
          steps {
            println "Stage running on ${env.NODE_NAME}"

            script {
              def (server, user, repo) = extractFromScmUrl()
              env.REPO_NAME = repo
            }
            dir(REPO_NAME) {
              checkoutScmShallow()
            }
          }
        }

        stage('Host application build') {
          steps {
            dir(REPO_NAME) {
              xcoreBuild(toolsVersion: params.TOOLS_VERSION, cmakeOpts: '-DUAC2_LOOPBACK=ON')
            }
          }
        }

        stage('Tests') {
          steps {
            dir("${REPO_NAME}/tests") {
              createVenv(reqFile: "requirements.txt")
              withVenv {
                // No test bench is connected to Jenkins. The test cases that
                // need it are skipped and stay in the results as skipped.
                runPytest("-v -n 1")
              }
            }
          }
        }

        // The test report reads tests/pytest_result.xml and
        // tests/pytest_result.inc, thus it must follow the tests.
        stage('Test report') {
          steps {
            dir(REPO_NAME) {
              createVenv()
              // Each skipped test case gives a traceability warning. This
              // must not make the build unstable.
              buildDocs(xmosdocVenvPath: ".", xmosdocVersion: params.XMOSDOC_VERSION, strict: false)
            }
          }
        }
      }
      post {
        cleanup {
          xcoreCleanSandbox()
        }
      }
    }
  }
}

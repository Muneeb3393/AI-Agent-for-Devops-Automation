import jenkins
import time

# ─────────────────────────────
# CONFIG
# ─────────────────────────────
JENKINS_URL   = "http://localhost:8080"
JENKINS_USER  = "user"
JENKINS_TOKEN = "11cf6367aa79d5d449e31db277048be79b"

# Connect
server = jenkins.Jenkins(
    JENKINS_URL,
    username=JENKINS_USER,
    password=JENKINS_TOKEN
)

# ─────────────────────────────
# FUNCTIONS
# ─────────────────────────────

def listpipelines():
    jobs = server.get_jobs()
    return [job['name'] for job in jobs]

def buildpipeline(name):
    server.build_job(name)
    time.sleep(3)
    build_number = server.get_job_info(name)['lastBuild']['number']
    return {"job": name, "build_number": build_number, "status": "triggered"}

def getBuildStatus(name, build_number=None):
    if build_number is None:
        build_number = server.get_job_info(name)['lastBuild']['number']
    build_info = server.get_build_info(name, build_number)
    status = build_info['result']
    if status is None:
        status = "BUILDING"
    return {"job": name, "build_number": build_number, "status": status}

def getBuildLogs(name, build_number=None):
    if build_number is None:
        build_number = server.get_job_info(name)['lastBuild']['number']
    logs = server.get_build_console_output(name, build_number)
    return logs

def getLastBuildNumber(name):
    job_info = server.get_job_info(name)
    build_number = job_info['lastBuild']['number']
    return build_number

def getTestReport(name, build_number=None):
    try:
        if build_number is None:
            build_number = server.get_job_info(name)['lastBuild']['number']
        report = server.get_build_test_report(name, build_number)
        return {
            "total": report['totalCount'],
            "passed": report['passCount'],
            "failed": report['failCount'],
            "skipped": report['skipCount']
        }
    except Exception as e:
        return {"error": f"No test report found: {e}"}

def retriggerBuild(name):
    last_build = getLastBuildNumber(name)
    server.build_job(name)
    return {"job": name, "retriggered_after": last_build, "status": "triggered"}

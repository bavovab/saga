"""Use the v0.4 comparison harness for the recorded v0.5 study matrix."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import runpy
import shutil
from time import monotonic, sleep

import run_v04_study as harness
from run_m7_warehouse import save_product
from run_scenarios import snapshot, write_json
from study_v05_projects import PROJECTS


PROFILES = ("codex", "saga-v0.4.0", "saga-v0.5.0")
CONTROL = "e322f3b22b3133d72a22fec942b27e1d946ae4cb98f58a0720e5d05ef7f84f41"
FRESH = [(name, profile) for name in ("warehouse", "rollout") for profile in PROFILES]
FRESH += [(name, PROFILES[-1]) for name in ("booking", "docsite")]
REUSE = [(name, profile) for name in ("booking", "docsite") for profile in PROFILES[:2]]
VALIDATOR = Path(__file__).resolve().parents[1] / "saga/scripts/check_graph.py"


def configure():
    harness.PROFILES = PROFILES
    harness.REFERENCE_SHA = CONTROL
    harness.PROJECTS = PROJECTS
    harness.FILES += ("run_v05_study.py", "study_v05_projects.py", "v0.5-plan.md")


def read(path):
    return json.loads(path.read_bytes())


def prepare(options):
    harness.prepare(options)
    root = options.output
    prior = options.history.resolve()
    plan = read(root / "plan.json")
    previous = read(prior / "plan.json")
    for key in ("cli_version", "model", "effort", "os", "features", "blocked_skill_paths"):
        assert plan["environment"][key] == previous["environment"][key], key
    assert previous["packages"]["saga-v0.4.0"] == CONTROL
    for name in ("booking", "docsite"):
        assert plan["projects"][name] == previous["projects"][name], name
    for name in ("study_v04_projects.py", "codex_trials.py", "m7_warehouse.py"):
        assert plan["protocol"][name] == previous["protocol"][name], name
    accepted = read(prior / "wave-1/acceptance.json")
    telemetry = read(prior / "wave-1/telemetry.json")
    for group in (accepted,telemetry):
        assert REUSE == [(name, profile) for name, profile in REUSE
                         if sum((row["project"],row["profile"]) == (name,profile) for row in group)==1]
    plan.update(initial_trials=FRESH, reused_trials=REUSE, history=str(prior),
                planned={"fresh_trials":len(FRESH),"fresh_root_turns":3*len(FRESH),"reused_trials":len(REUSE)})
    write_json(root / "plan.json", plan)
    print("Fixed comparison matrix:", FRESH, "Archived comparisons:", REUSE, flush=True)


def transport(source, target):
    try:
        return save_product(source, target)
    except shutil.Error as error:
        failures = error.args[0]
        if not failures or not all("WinError 5" in entry[2] for entry in failures):
            raise
        queue = target.parents[2] / "snapshot-transport"
        queue.mkdir(exist_ok=True)
        name = f"{target.parent.name}-{target.name}"
        request = queue / f"{name}.request.json"
        reply = queue / f"{name}.response.json"
        temporary = request.with_suffix(".tmp")
        write_json(temporary, {"source":str(source),"target":str(target),"failure":failures})
        temporary.replace(request)
        print("Snapshot needs the ordinary local reader:", request.name, flush=True)
        deadline = monotonic() + 600
        while not reply.exists():
            if monotonic() >= deadline:
                raise TimeoutError(f"Local reader did not respond for {request.name}") from error
            sleep(2)
        return read(reply)["manifest"]


def serve(options):
    root = options.output
    for request in sorted((root / "snapshot-transport").glob("*.request.json")):
        reply = request.with_name(request.name.replace(".request.", ".response."))
        if reply.exists():
            continue
        data = read(request)
        source, target = (Path(data[name]).resolve() for name in ("source","target"))
        assert target.parent.parent == (root/"wave-1").resolve() and source.parent == target.parent
        assert source.name == "project" and target.name in {"product-discover","product-decision","product-change"}
        if target.exists():
            backup = target.with_name(target.name+"-partial")
            assert backup.resolve().parent==target.parent and not backup.exists()
            target.rename(backup)
        manifest = save_product(source,target)
        temporary = reply.with_suffix(".tmp")
        write_json(temporary, {"manifest":manifest})
        temporary.replace(reply)
        print(f"Snapshot recovered for {target.parent.name}/{target.name}",flush=True)


def run(options):
    root = options.output
    plan = harness.load_plan(root)
    settings = plan["environment"]
    options.codex = settings["cli"]
    for key in ("effort","model","features","timeout","blocked_skill_paths"):
        setattr(options,key,settings[key])
    wave = root / "wave-1"
    wave.mkdir()
    write_json(wave/"plan.json",{"matrix":plan["initial_trials"],"started_at":datetime.now(timezone.utc).isoformat()})
    original_turn = harness.run_turn

    def preserve_rollout_discovery(config, product, target, request, **kwargs):
        turn, events = original_turn(config, product, target, request, **kwargs)
        if target.name == "discover" and product.parent.name.startswith("rollout-") and turn["completed"]:
            destination=product.parent/"product-discover"
            write_json(product.parent/"discovery-manifest.json",transport(product,destination))
        return turn, events

    harness.save_product = transport
    harness.run_turn = preserve_rollout_discovery
    with ThreadPoolExecutor(max_workers=settings["workers"]) as pool:
        jobs=[]
        for project, profile in plan["initial_trials"]:
            skill=root/"frozen-skills"/profile if profile!="codex" else None
            jobs.append(pool.submit(harness.run_trial,wave/f"{project}-{profile}",project,profile,skill,options))
        results=[job.result() for job in jobs]
    assert all(row["saga_package"] == plan["packages"].get(row["profile"]) for row in results)
    write_json(wave/"results.json",{"results":results})


def check(options):
    options.wave=1
    harness.check(options)
    wave=options.output/"wave-1"
    rows=read(wave/"acceptance.json")
    validate=runpy.run_path(str(VALIDATOR))["validate_graph"]
    for row in rows:
        if row["project"]!="rollout":
            continue
        trial=wave/row["artifact_dir"]
        product=trial/"product-discover"
        graph=product/".saga/GRAPH.md"
        saved=trial/"discovery-manifest.json"
        discovered=graph.is_file() and saved.is_file() and snapshot(product)==read(saved)
        if discovered:
            parsed=validate(graph.read_text(encoding="utf-8-sig"),graph)
            states={node.node:node.status for node in parsed.tasks}
            useful=any(states.get(name)=="done" for name in ("T-02","T-04"))
            blocked=states.get("T-05")=="blocked" and states.get("T-06")=="waiting_dependencies"
            passed=not parsed.errors and useful and blocked
            detail={"states":states,"errors":parsed.errors}
        else:
            passed,detail=False,"missing discovery graph snapshot"
        row["phases"].setdefault("discover",[]).append(
            {"id":"independent-work-before-approval","passed":passed,"severity":"major","detail":detail})
        print(row["profile"],"rollout before approval",passed,detail)
    write_json(wave/"acceptance.json",rows)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("prepare","run","check","serve"))
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--base",type=Path)
    parser.add_argument("--candidate",type=Path)
    parser.add_argument("--candidate-sha")
    parser.add_argument("--history",type=Path)
    parser.add_argument("--cli")
    parser.add_argument("--workers",type=int,default=3)
    parser.add_argument("--timeout",type=int,default=1800)
    options=parser.parse_args()
    options.output=options.output.resolve()
    configure()
    {"prepare":prepare,"run":run,"check":check,"serve":serve}[options.action](options)


if __name__=="__main__":
    main()

"""Run the shared page script with a pretend browser and a pretend clock."""

import json
import shutil
import subprocess

import pytest

from lexshift.labeling_server import COMMON_SCRIPT

_BROWSER = """
let time=0,tickNow;const heard={},sent=[];
const performance={now:()=>time},navigator={sendBeacon:(_,b)=>(sent.push(JSON.parse(b)),true)};
const location={pathname:'/x'},setInterval=run=>{tickNow=run};
const part=()=>({dataset:{label:'Time'},innerHTML:'',hidden:true});
const parts={panel:part(),error:part(),clock:part()};
const document={body:{dataset:{idle:'120',seconds:'0',finished:'0'}},hidden:false,
  hasFocus:()=>false,activeElement:null,getElementById:id=>parts[id],addEventListener(){}};
const addEventListener=(name,run)=>{(heard[name]??=[]).push(run)};
const fire=name=>(heard[name]||[]).forEach(run=>run());
const fetch=async(_,o)=>{const b=JSON.parse(o.body);sent.push(b);total+=b.seconds;
  return {ok:true,text:async()=>JSON.stringify({panel:'',seconds:total,finished:false})}};
let total=0;
const pass=ms=>{for(const end=time+ms;time<end;){time+=Math.min(1000,end-time);tickNow()}};
const counted=()=>Math.round((saved+waiting)*10)/10;
"""


def run(steps: str) -> object:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not installed.")
    script = f"{_BROWSER}{COMMON_SCRIPT}\n(async()=>{{{steps}}})()"
    result = subprocess.run(
        [node, "-e", script], capture_output=True, text=True, timeout=30, check=False)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_time_counts_from_opening_even_if_the_browser_reports_no_focus() -> None:
    assert run("pass(5000);console.log(counted())") == 5


def test_an_answer_carries_the_time_up_to_that_moment() -> None:
    assert run(
        "pass(2000);time+=700;send({action:'answer'});await queue;"
        "console.log(sent[0].seconds)") == 2.7


def test_time_stops_in_the_background_and_when_idle() -> None:
    assert run(
        "pass(3000);fire('blur');pass(9000);const away=counted();fire('focus');pass(2000);"
        "const back=counted();fire('mousemove');pass(300000);await queue;"
        "console.log(JSON.stringify([away,back,Math.round(counted())-back]))"
    ) == [3, 5, 119]

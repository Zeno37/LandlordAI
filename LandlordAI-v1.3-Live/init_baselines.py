"""Explicit import of the frozen v0.7 policy and learning anchor for v0.8."""
from pathlib import Path
import run

SOURCE = run.ROOT.parent / "LandlordAI-Fast-v0.7"
SOURCE_ENGINE = "115676ae83c33f9ac3b1b4396b27cafdf2e1089f956a330ed7c740f8309e08b3"
SOURCES = {
    "start": ("runs/real/g006644_v0021/model.json",
              "81a130035e90554f811060aa8dc72c2ef98074bcd71c1ce57b06c1c1b6cdba10"),
    "prior": ("baselines/prior.json",
              "694cb882e2caccaf1d56018ab41438b902660d56ab5295a203d7bb55dd1e00b1"),
}


def initialize():
    run.require(run.SCHEMA=="lbal-fast-v0.8", "初始化程序与训练器版本不一致。")
    run.require(run.BIN.is_file(), "缺少 v0.8 的 lab.exe。")
    run.HASH=run.file_hash(run.BIN)
    names,defaults=zip(*(s.split() for s in run.engine("names").splitlines()))
    run.require(len(names)==len(set(names))==709,"计算核心的权重表不完整。")
    run.NAMES=names
    run.INIT=list(map(float,defaults))
    directory=run.ROOT/"baselines"
    staged={}
    record=dict(schema=run.SCHEMA,engine=run.HASH,sources={})
    for key,(name,sha) in SOURCES.items():
        src=SOURCE/name
        run.require(run.file_hash(src)==sha,"来源文件与冻结记录不一致 "+name)
        old=run.load(src)
        run.require(old["schema"]=="lbal-fast-v0.7" and old["engine"]==SOURCE_ENGINE,
                    "旧策略与对应计算核心不一致。")
        if key=="start":
            run.require((old["generation"],old["version"])==(6644,21),"来源版本不一致。")
        # Never transfer a generation counter, validation outcome or optimiser state.
        model=dict(schema=run.SCHEMA,engine=run.HASH,names=old["names"],
                   generation=0,version=0,best=old["best"])
        staged[key]=run.check_state(model)
        record["sources"][key]=dict(path=name,sha256=sha,engine=old["engine"],
                                    generation=old["generation"],version=old["version"])
    for key,model in staged.items():
        run.save(directory/(key+".json"),model)
    run.save(directory/"migration.json",record)
    run.init()
    run.snapshot(directory/"prior.json")
    print("v0.8 初始模型与锚点已核对，沿用 v0.7 第 6644 代 v21 的 709 项权重。")


if __name__=="__main__":
    try:
        initialize()
    except (ValueError,OSError,KeyError) as e:
        raise SystemExit(str(e))

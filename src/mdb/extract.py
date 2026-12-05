import sqlite3
import sys
from importlib import import_module
from os.path import realpath
from pathlib import Path, PurePath

sys.path.append(realpath("src"))
from common import patch, utils
from common.constants import GAME_MASTER_FILE
from common.types import TranslationFile
from datatransfer import DataTransfer

checkPatched = import_module("import").checkPatched

def extract(db: sqlite3.Connection, stmt: str, savePath: Path, dt=False):
    # In the spirit of the original db patch, we don't modify old files to keep the db order
    savePath = savePath.with_suffix(".json")
    try:
        oldData = TranslationFile(savePath)
    except FileNotFoundError:
        print(f"File not found, creating new: {savePath}")
        oldData = None
    transferExisting = DataTransfer(oldData) if dt else None
    use_new_systxt_fmt = "character_system_text" in savePath.parts
    if use_new_systxt_fmt:
        newData = []
        stmt = stmt.replace("DISTINCT", "DISTINCT voice_id,")
        if oldData:
            oldData.version = TranslationFile.latestVersion
            oldData.data["type"] = "systext"
    else:
        newData = {}
    cur = db.execute(stmt)

    for row in cur:
        jpVal = row[1 if use_new_systxt_fmt else 0]
        if oldData:
            if oldData.version > TranslationFile.ver_offset_mdb:
                enVal = oldData.textBlocks.get(jpVal, "")
            else:
                assert use_new_systxt_fmt
                tgt_block = oldData.textBlocks.find("idx", str(row[0])) or oldData.textBlocks.find("idx", row[0])
                enVal = tgt_block.get("enText", "")
        else:
            enVal = ""
        if transferExisting and enVal == "":
            lookupBlock = {"jpText": jpVal, "enText": enVal}
            transferExisting(lookupBlock)
            enVal = lookupBlock.get("enText", "")
        if use_new_systxt_fmt:
            newData.append({"jpText": jpVal, "enText": enVal, "idx": str(row[0])})
        else:
            newData[jpVal] = enVal
    if oldData:
        oldData.textBlocks = newData
        oldData.save()
    else:
        if use_new_systxt_fmt:
            o = {'version': 6, 'type': "systext", "char_id": stmt[-5:-1],'lineLength': 0, 'text': newData}
        else:
            o = {'version': 101, 'type': "mdb", 'lineLength': 0, 'text': newData}
        utils.writeJson(savePath, o)


def parseArgs():
    ap = patch.Args("Extracts master.mdb data for translation", defaultArgs=False)
    ap.add_argument("-src", default=GAME_MASTER_FILE, help="Path to master.mdb file")
    ap.add_argument("-dst", default="translations/mdb", type=Path, help="Extraction path")
    ap.add_argument("--skill-data", action="store_true", help="Extracts skill data (requires nodeJS)")
    ap.add_argument("-f", "--file", help="Extract specific file name (as found in index.json)")
    ap.add_argument("--forced", action="store_true", help="Ignore mdb patch state")
    ap.add_argument("-dt", "--datatransfer", action="store_true", help="Try to Find similar entries")
    return ap.parse_args()

class MdbIndex:
    def __init__(self, idxPath: str):
        self.idx = utils.readJson(idxPath)
    def parseListSQL(self, l: list):
        base = list()
        complex = list()
        for x in l:
            if isinstance(x, int):
                base.append(str(x))
            else:
                complex.append(self.parseValueSQL(x))
        complex = f" OR {' OR '.join(complex)}" if complex else ""
        return f"{self.spec} IN ({','.join(base)}){complex}"
    def parseDictSQL(self, d: dict):
        sqlText = d.get('sql')
        val = self.parseValueSQL(d['spec'])
        return f"({val} AND {sqlText})" if sqlText else val
    def parseValueSQL(self, val):
        if isinstance(val, list):
            return self.parseListSQL(val)
        elif isinstance(val, dict):
            return self.parseDictSQL(val)
        else:
            return f"{self.spec} = {val}"
    def parseSQL(self, fnFilter = None):
        '''Translates index file to programmatic extraction info.'''
        for entry in self.idx:
            stmt = f"SELECT DISTINCT {entry['field']} FROM {entry['table']}"
            outPathRel = entry['table'] if entry.get("subdir") else ""
            self.spec = entry.get("specifier")
            if self.spec:
                for filename, val in entry['files'].items():
                    if val is None or (fnFilter and filename != fnFilter): continue
                    yield stmt + f" WHERE {self.parseValueSQL(val)};", PurePath(outPathRel, filename)
            else:
                if fnFilter and entry['file'] != fnFilter: continue
                yield stmt+";", PurePath(outPathRel, entry['file'])


def main():
    args = parseArgs()
    if not args.forced and checkPatched(args.src):
        print("master.mdb is patched, aborting extract.")
        return
    if args.skill_data:
        print("Extracting skill data...")
        # This is just a QoL thing
        from subprocess import run
        run(["node", "src/scripts/extract-skill-data.js", args.src], check=True)
        import textprocess
        textprocess.main(patch.Args.fake(src=Path("translations/mdb/alt/skill-desc.json"), lineLength=-1, targetLines=99, forceResize=True))
    else:
        print("Extracting standard text...")
        with sqlite3.connect(args.src) as db:
            for stmt, outPathRel in MdbIndex("src/mdb/index.json").parseSQL(args.file):
                extract(db, stmt, args.dst / outPathRel, args.datatransfer)
        db.close()


if __name__ == '__main__':
    main()

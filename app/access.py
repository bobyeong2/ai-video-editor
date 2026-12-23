"""Local account provisioning, expiring web sessions and organisation membership."""
import argparse
from contextlib import closing
from contextvars import ContextVar
from getpass import getpass
import hashlib
import hmac
import re
import secrets
import sqlite3
import time
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app import web_media as media

router = APIRouter(prefix="/api/session")
identity: ContextVar[tuple[str, str, str]] = ContextVar("studio_identity")


def connect() -> sqlite3.Connection:
    media.ROOT.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(media.ROOT / "access.sqlite3", timeout=10)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS organizations(name TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS members(name TEXT PRIMARY KEY, org TEXT NOT NULL,
            role TEXT NOT NULL, salt BLOB NOT NULL, verifier BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, member TEXT NOT NULL, expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS owners(media TEXT PRIMARY KEY, org TEXT NOT NULL, creator TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS attempts(peer TEXT PRIMARY KEY, since INTEGER, count INTEGER);
        CREATE TABLE IF NOT EXISTS memberships(member TEXT NOT NULL, org TEXT NOT NULL,
            role TEXT NOT NULL, PRIMARY KEY(member,org));
        CREATE TABLE IF NOT EXISTS active_org(token TEXT PRIMARY KEY, org TEXT NOT NULL);
        INSERT OR IGNORE INTO memberships SELECT name,org,role FROM members;
    """)
    return db


def provision(name: str, org: str, role: str, password: str, claim: bool = False,
              *, new_org: bool = False) -> None:
    if not name.strip() or not org.strip() or role not in {"owner","admin","editor","reviewer","viewer"} or len(password) < 12:
        raise ValueError("조직·사용자·역할을 지정하고 12자 이상의 비밀번호를 입력하세요.")
    salt = secrets.token_bytes(16)
    verifier = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)
    with closing(connect()) as db, db:
        if new_org:
            db.execute("INSERT INTO organizations VALUES (?)", (org,))
        else:
            db.execute("INSERT OR IGNORE INTO organizations VALUES (?)", (org,))
        db.execute("INSERT INTO members VALUES (?,?,?,?,?)", (name,org,role,salt,verifier))
        db.execute("INSERT INTO memberships VALUES (?,?,?)", (name,org,role))
        if claim:
            for path in media.ROOT.glob("*/meta.json"):
                db.execute("INSERT OR IGNORE INTO owners VALUES (?,?,?)", (path.parent.name,org,name))


def assign(media_id: UUID) -> None:
    name, org, _ = identity.get()
    with closing(connect()) as db, db:
        db.execute("INSERT INTO owners VALUES (?,?,?)", (str(media_id), org, name))


def owned() -> set[str]:
    with closing(connect()) as db:
        return {r[0] for r in db.execute("SELECT media FROM owners WHERE org=?", (identity.get()[1],))}


def same_site(request: Request) -> None:
    if request.method not in {"GET","HEAD","OPTIONS"} and (
        request.headers.get("sec-fetch-site") == "cross-site" or
        request.headers.get("origin", str(request.base_url).rstrip("/")) != str(request.base_url).rstrip("/")
    ):
        raise HTTPException(403, "다른 사이트에서의 변경 요청입니다.")


async def authorize(request: Request):
    same_site(request)
    digest = hashlib.sha256(request.cookies.get("studio_session","").encode()).hexdigest()
    with closing(connect()) as db:
        user = db.execute("SELECT m.name,b.org,b.role FROM sessions s JOIN members m ON m.name=s.member "
                          "LEFT JOIN active_org a ON a.token=s.token JOIN memberships b "
                          "ON b.member=m.name AND b.org=COALESCE(a.org,m.org) WHERE s.token=? AND s.expires>?",
                          (digest,int(time.time()))).fetchone()
        if not user:
            raise HTTPException(401, "로그인이 필요합니다.")
        route = request.scope["route"].path
        switching = route == "/api/session/organization"
        if user[2] == "viewer" and not switching and request.method not in {"GET","HEAD"}:
            raise HTTPException(403, "편집 권한이 필요합니다.")
        if user[2] == "reviewer" and request.method not in {"GET","HEAD"} and not switching and not route.endswith("/approve"):
            raise HTTPException(403, "검토자는 승인만 가능합니다.")
        glossary_edit = route == "/api/glossary/{term:path}" and user[2] == "editor"
        if request.method == "DELETE" and user[2] not in {"admin","owner"} and not glossary_edit:
            raise HTTPException(403, "삭제는 관리자만 가능합니다.")
        mid = request.path_params.get("media_id")
        if mid and not db.execute("SELECT 1 FROM owners WHERE media=? AND org=?", (str(mid), user[1])).fetchone():
            raise HTTPException(404, "영상을 찾을 수 없습니다.")
        if user[2] == "viewer" and not switching and route not in {
            "/api/session/memberships","/api/media","/api/media/{media_id}/jobs","/api/media/{media_id}/thumbnail",
            "/api/media/{media_id}/jobs/{job_id}/files/{name}"}:
            raise HTTPException(403, "완성된 영상만 열람할 수 있습니다.")
        if user[2] == "viewer" and "job_id" in request.path_params:
            from app.web_jobs import job_dir
            path = job_dir(UUID(str(mid)),UUID(str(request.path_params["job_id"])))
            if media.read(path/"task.json")["kind"] != "export" or media.read(path/"state.json")["status"] != "done":
                raise HTTPException(404)
            # View-only: the final video (or its episodes) may be streamed, but not
            # individual clips, edit decision lists, captions or raw JSON metadata.
            name = request.path_params.get("name")
            if name is not None and not re.fullmatch(r"final\.mp4|episode-\d+\.mp4", name):
                raise HTTPException(404)
    token = identity.set(user)
    try:
        yield
    finally:
        identity.reset(token)


class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=1024, repr=False)


class Registration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(max_length=200, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    organization: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=12, max_length=1024, repr=False)

    @field_validator("organization")
    @classmethod
    def clean_org(cls, name: str) -> str:
        if not name.strip():
            raise ValueError("조직 이름이 필요합니다.")
        return name.strip()


@router.post("/signup", status_code=201)
def signup(data: Registration, request: Request) -> dict:
    same_site(request)
    try:
        provision(data.email, data.organization, "owner", data.password, new_org=True)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "이미 사용 중인 계정 또는 조직 이름입니다.") from exc
    return {"username":data.email, "organization":data.organization, "role":"owner"}


class OrgChoice(BaseModel):
    organization: str


class MemberRole(BaseModel):
    username: str
    role: Literal["editor","reviewer","viewer"]


@router.get("/memberships", dependencies=[Depends(authorize)])
def memberships() -> dict:
    user, current, role = identity.get()
    with closing(connect()) as db:
        rows = db.execute("SELECT org,role FROM memberships WHERE member=? ORDER BY org",(user,)).fetchall()
    return {"active":current,"role":role,"memberships":[{"organization":o,"role":r} for o,r in rows]}


@router.post("/organization", dependencies=[Depends(authorize)])
def switch_org(data: OrgChoice, request: Request) -> dict:
    user = identity.get()[0]
    token = hashlib.sha256(request.cookies["studio_session"].encode()).hexdigest()
    with closing(connect()) as db, db:
        if not db.execute("SELECT 1 FROM memberships WHERE member=? AND org=?", (user,data.organization)).fetchone():
            raise HTTPException(403)
        db.execute("INSERT OR REPLACE INTO active_org VALUES (?,?)",(token,data.organization))
    return {"active":data.organization}


@router.put("/members", dependencies=[Depends(authorize)])
def set_role(data: MemberRole) -> dict:
    _, org, role = identity.get()
    if role not in {"owner","admin"}:
        raise HTTPException(403)
    with closing(connect()) as db, db:
        if not db.execute("SELECT 1 FROM members WHERE name=?",(data.username,)).fetchone():
            raise HTTPException(404, "가입된 계정이 필요합니다.")
        changed = db.execute("INSERT INTO memberships VALUES (?,?,?) ON CONFLICT(member,org) DO UPDATE "
                             "SET role=excluded.role WHERE memberships.role NOT IN ('owner','admin')",
                             (data.username,org,data.role))
        if not changed.rowcount:
            raise HTTPException(409,"조직 소유자의 역할은 변경할 수 없습니다.")
    return {"organization":org,"role":data.role}


@router.post("/login")
def login(data: Credentials, request: Request, response: Response) -> dict:
    same_site(request)
    peer = request.client.host if request.client else "local"
    now = int(time.time())
    with closing(connect()) as db, db:
        db.execute("DELETE FROM attempts WHERE since<=?",(now-300,))
        db.execute("INSERT INTO attempts VALUES (?,?,1) ON CONFLICT(peer) DO UPDATE SET count=count+1",
                   (peer,now))
        count = db.execute("SELECT count FROM attempts WHERE peer=?",(peer,)).fetchone()[0]
    if count > 20:
        raise HTTPException(429, "잠시 후 다시 시도하세요.")
    with closing(connect()) as db, db:
        member = db.execute("SELECT salt,verifier FROM members WHERE name=?", (data.username,)).fetchone()
        actual = hashlib.scrypt(data.password.encode(), salt=member[0] if member else bytes(16), n=16384,r=8,p=1)
        if not member or not hmac.compare_digest(actual,member[1]):
            raise HTTPException(401, "사용자 이름 또는 비밀번호가 맞지 않습니다.")
        db.execute("DELETE FROM attempts WHERE peer=?", (peer,))
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        db.execute("DELETE FROM sessions WHERE expires<=?", (now,))
        db.execute("INSERT INTO sessions VALUES (?,?,?)",
                   (hashlib.sha256(token.encode()).hexdigest(),data.username,now+43200))
    response.set_cookie("studio_session", token, httponly=True, samesite="strict",
                        secure=request.url.scheme=="https", max_age=43200)
    return {"authenticated": True}


@router.post("/logout")
def logout(request: Request, response: Response) -> dict:
    same_site(request)
    digest = hashlib.sha256(request.cookies.get("studio_session","").encode()).hexdigest()
    with closing(connect()) as db, db:
        db.execute("DELETE FROM sessions WHERE token=?", (digest,))
        db.execute("DELETE FROM active_org WHERE token=?", (digest,))
    response.delete_cookie("studio_session")
    return {"authenticated": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("username")
    parser.add_argument("--org", required=True)
    parser.add_argument("--role", choices=["owner","admin","editor","reviewer","viewer"], required=True)
    parser.add_argument("--claim-existing", action="store_true")
    args = parser.parse_args()
    provision(args.username, args.org, args.role, getpass("Password: "), args.claim_existing)

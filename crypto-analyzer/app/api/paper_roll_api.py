"""Project endpoints for the simulated rolling futures wallet."""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, StrictBool

from app.auth.dependencies import get_current_user
from app.services import paper_roll
from app.web.template_pages import render_desktop_page

router = APIRouter(tags=['模拟滚仓'])


class EntryControl(BaseModel):
    paused: StrictBool


@router.get('/paper_roll')
async def page(request: Request):
    return render_desktop_page(request, 'paper_roll.html')


@router.get('/api/paper-roll')
def wallet():
    data = paper_roll.dashboard()
    data.pop('pid', None)
    return data


@router.post('/api/paper-roll/entries')
def entries(body: EntryControl, user: dict = Depends(get_current_user)):
    if user.get('role') != 'admin':
        raise HTTPException(status_code=403, detail='仅管理员可控制模拟开仓')
    paper_roll.set_paused(body.paused)
    return wallet()

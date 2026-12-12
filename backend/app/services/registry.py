from app.models import Skill, Worker
from app.services.crud import CrudService

worker_service = CrudService(Worker, "Worker")
skill_service = CrudService(Skill, "Skill")

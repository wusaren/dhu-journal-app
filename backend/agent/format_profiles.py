"""Explicit detector profiles, shared by the web adapter and Core decisions."""

DEFAULT_PROFILE = 'master_thesis'
ENGLISH_PROFILE = 'english_journal'
ENGLISH_DEFAULT_MODULES = ('Title', 'Abstract', 'Keywords', 'Content', 'Formula', 'Figure', 'Table')
ENGLISH_MODULES = (*ENGLISH_DEFAULT_MODULES, 'Chinese_section')
PROFILES = {
    DEFAULT_PROFILE: {'label': '硕士论文', 'template_dir': 'Chinese_paper_detect_templates'},
    ENGLISH_PROFILE: {'label': '英文期刊论文', 'template_dir': 'paper_detect_templates'},
}


def validate_profile(value):
    if not isinstance(value, str) or value not in PROFILES:
        raise ValueError('请选择硕士论文或英文期刊论文检测类型。')
    return value


def result_profile(result):
    return (result.get('data') or {}).get('format_profile', DEFAULT_PROFILE)


def create_format_service(profile=DEFAULT_PROFILE):
    validate_profile(profile)
    if profile == ENGLISH_PROFILE:
        from services.english_paper_format_service import EnglishPaperFormatService
        return EnglishPaperFormatService()
    from services.paper_format_service import ChinesePaperFormatService
    return ChinesePaperFormatService()


class FileFormatProfiles:
    """Application metadata only; does not migrate the shared MySQL tables."""

    def __init__(self):
        from agent.task_store import AgentTaskStore
        self.store = AgentTaskStore()
        with self.store._connect() as database:
            database.execute('CREATE TABLE IF NOT EXISTS agent_file_profiles (file_id INTEGER PRIMARY KEY, profile TEXT NOT NULL)')

    def all(self):
        with self.store._connect() as database:
            return {row['file_id']: row['profile'] for row in database.execute('SELECT file_id,profile FROM agent_file_profiles')}

    def get(self, file_id):
        with self.store._connect() as database:
            row = database.execute('SELECT profile FROM agent_file_profiles WHERE file_id=?', (file_id,)).fetchone()
        return row['profile'] if row else DEFAULT_PROFILE

    def set(self, file_id, profile):
        validate_profile(profile)
        if type(file_id) is not int or file_id <= 0:
            raise ValueError('论文编号不正确。')
        with self.store._connect() as database:
            database.execute('INSERT INTO agent_file_profiles (file_id,profile) VALUES (?,?) ON CONFLICT(file_id) DO UPDATE SET profile=excluded.profile', (file_id, profile))

    def delete(self, file_id):
        with self.store._connect() as database:
            database.execute('DELETE FROM agent_file_profiles WHERE file_id=?', (file_id,))

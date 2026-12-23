import math,struct,wave,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.core.config import settings
from app.database.connection import SessionLocal
from app.database.migrations import upgrade_database
from app.database.models import Asset,Chapter,Character,MemoryFact,Project,Scene,Shot,Story

def main():
    upgrade_database();db=SessionLocal()
    try:
        project=Project(name="The Clockwork Aurora",story_title="The Clockwork Aurora",description="An original deterministic StoryForge demonstration.",genre="Science fantasy",target_duration_minutes=3,status="active");db.add(project);db.flush();story=Story(project_id=project.id,title=project.story_title,premise="Three unlikely allies repair a machine that paints dawn across a frozen city.",outline="The aurora fails; the team crosses the rooftops; they restore dawn.",content="When the artificial dawn goes dark, engineer Ilya, courier Sen, and archivist Noma follow a trail of fallen starlight to the city's oldest tower.",approved=True);db.add(story);db.flush()
        characters=[("Ilya Voss","Engineer","Patient and precise"),("Sen Aru","Courier","Bold and quick-witted"),("Noma Vale","Archivist","Curious and compassionate")]
        for name,role,personality in characters:db.add(Character(project_id=project.id,name=name,role=role,personality=personality))
        db.add(MemoryFact(project_id=project.id,category="world",subject="Aurora Engine",fact="The engine creates the city's artificial sunrise.",source="demo",locked=True))
        chapters=[Chapter(story_id=story.id,position=1,title="The Missing Dawn",summary="The aurora fails."),Chapter(story_id=story.id,position=2,title="A Sky Repaired",summary="The team restores the engine.")]
        db.add_all(chapters);db.flush();root=(settings.projects_root.resolve()/project.id);(root/"images").mkdir(parents=True,exist_ok=True);(root/"audio").mkdir(exist_ok=True);(root/"subtitles").mkdir(exist_ok=True)
        scene_specs=[(chapters[0],"Darkness at Morning","Frozen Plaza","The promised sunrise does not appear."),(chapters[0],"Across the Roofs","Old Quarter","The three allies race toward the tower."),(chapters[1],"The Aurora Engine","Sky Tower","They restore the machine and dawn returns.")]
        for i,(chapter,title,location,narration) in enumerate(scene_specs,1):
            scene=Scene(project_id=project.id,chapter_id=chapter.id,position=i,title=title,description=narration,location=location,narration=narration,estimated_duration_seconds=20,approved=True);db.add(scene);db.flush()
            for j in range(1,3):
                shot=Shot(scene_id=scene.id,position=j,description=f"{title}, shot {j}",visual_prompt=f"cinematic science fantasy, {location}, consistent heroes",camera="wide" if j==1 else "medium",duration_seconds=5,approved=True);db.add(shot);db.flush();relative=f"images/demo-{i}-{j}.svg";(root/relative).write_text(f'<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720"><rect width="100%" height="100%" fill="#10152b"/><text x="50%" y="48%" text-anchor="middle" fill="#a78bfa" font-size="48">{title}</text><text x="50%" y="58%" text-anchor="middle" fill="white" font-size="26">Shot {j}</text></svg>',encoding="utf-8");db.add(Asset(project_id=project.id,shot_id=shot.id,asset_type="image",relative_path=relative,provider="deterministic-demo",provenance='{"license":"CC0","synthetic":true}',approved=True))
        srt="1\n00:00:00,000 --> 00:00:05,000\nThe artificial dawn has failed.\n";(root/"subtitles/demo.srt").write_text(srt,encoding="utf-8");db.add(Asset(project_id=project.id,asset_type="subtitle",relative_path="subtitles/demo.srt",provider="deterministic-demo",provenance='{"license":"CC0"}',approved=True))
        with wave.open(str(root/"audio/demo-tone.wav"),"wb") as out:
            out.setparams((1,2,16000,0,"NONE","not compressed"));out.writeframes(b"".join(struct.pack("<h",int(1200*math.sin(2*math.pi*440*n/16000))) for n in range(16000)))
        db.add(Asset(project_id=project.id,asset_type="audio",relative_path="audio/demo-tone.wav",provider="deterministic-demo",provenance='{"license":"CC0","purpose":"test tone"}',approved=True));db.commit();print(f"Created demo project {project.id}")
    finally:db.close()
if __name__=="__main__":main()

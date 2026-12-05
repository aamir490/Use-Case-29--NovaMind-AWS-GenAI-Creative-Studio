import { Github, Linkedin, Sparkles } from "lucide-react";
import { BRANDING } from "@/lib/branding";

export function DeveloperCredit() {
  return <section className="developer-credit" aria-label="Developer credit">
    <div className="developer-credit-mark"><Sparkles size={23}/></div>
    <div className="developer-credit-copy"><span className="eyebrow">THE PERSON BEHIND THE EXPERIENCE</span><h2>Designed &amp; Engineered by Aamir Imran Ahmed</h2><p>AWS Generative AI &amp; Agentic AI Engineering</p></div>
    <div className="developer-socials">
      <a href={BRANDING.linkedin} target="_blank" rel="noopener noreferrer" aria-label="Aamir Imran Ahmed on LinkedIn"><Linkedin size={19}/><span>LinkedIn</span></a>
      <a href={BRANDING.github} target="_blank" rel="noopener noreferrer" aria-label="Aamir Imran Ahmed on GitHub"><Github size={19}/><span>GitHub</span></a>
    </div>
  </section>;
}

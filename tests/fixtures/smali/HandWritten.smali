.class public LHandWritten;
.super Ljava/lang/Object;

.field public myField:I

.method public static helper()V
    .locals 0
    return-void
.end method

.method public test(I)V
    .locals 2
    .param p1, "namedParam"    # I
    .local v0, "namedLocal":I

    const/4 v0, 0x1
    iget v1, p0, LHandWritten;->myField:I
    invoke-static {}, LHandWritten;->helper()V
    const-class v1, LHandWritten;
    if-eqz v0, :cond_0
    goto :cond_0
    :cond_0
    return-void
.end method
